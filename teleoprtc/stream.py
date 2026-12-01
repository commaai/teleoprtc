import abc
import asyncio
import contextlib
import dataclasses
import functools
import logging
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple, Union

from libdatachannel import DataChannel, PeerConnection, Track, parse_sdp

from teleoprtc.decoder import RtcpReceiverReport, _decode_receiver_reports
from teleoprtc.tracks import TiciVideoStreamTrack, parse_video_track_id


@dataclasses.dataclass
class StreamingOffer:
  sdp: str
  video: List[str]


@dataclasses.dataclass
class RTCSessionDescription:
  sdp: str
  type: str


ConnectionProvider = Callable[[StreamingOffer], Awaitable[RTCSessionDescription]]
MessageHandler = Callable[[Union[bytes, str]], None]

ICE_SERVERS = ["stun:stun.l.google.com:19302"]
# the peers negotiate the smaller of their limits, so this only raises it when both sides allow it
MAX_MESSAGE_SIZE = 16 * 1024 * 1024
CODECS = {"video": "H264", "audio": "OPUS"}
# payload types used when offering; when answering they come from the offer
PAYLOAD_TYPES = {"video": 96, "audio": 111}
SENDING = ("sendonly", "sendrecv")
RECEIVING = ("recvonly", "sendrecv")


def _description(description: Optional[Tuple[str, str]]) -> Tuple[str, str]:
  assert description is not None, "Session description is not set"
  return description


class WebRTCBaseStream(abc.ABC):
  """
  One peer connection: receive tracks, send tracks fed from producer tracks, and one "data" messaging channel.

  libdatachannel runs every callback on the asyncio loop the PeerConnection was created on, so a stream must be created
  (builder.stream()) with that loop running, and none of the handlers below need a thread hand-off.

  A producer track is any object with `kind` ("video" | "audio"), `id` and `async recv()`, returning a packet with
  `bytes(packet)` (one H264 Annex B access unit or one Opus packet) and `packet.pts` in RTP clock units.
  """
  def __init__(self,
               consumed_camera_types: List[str],
               consume_audio: bool,
               video_producer_tracks: List[TiciVideoStreamTrack],
               audio_producer_tracks: List[Any],
               should_add_data_channel: bool,
               bind_address: Optional[str] = None):
    self.peer_connection = PeerConnection(ICE_SERVERS, MAX_MESSAGE_SIZE, bind_address)
    self.expected_incoming_camera_types = consumed_camera_types
    self.expected_incoming_audio = consume_audio

    self.incoming_camera_tracks: Dict[str, Track] = {}
    self.incoming_audio_tracks: List[Track] = []
    self.outgoing_video_tracks = video_producer_tracks
    self.outgoing_audio_tracks = audio_producer_tracks

    self.should_add_data_channel = should_add_data_channel
    self.expects_messaging_channel = should_add_data_channel  # ours, or the one the remote's offer announces
    self.messaging_channel: Optional[DataChannel] = None
    self.incoming_message_handlers: List[MessageHandler] = []
    self._senders: List[Tuple[Track, Any]] = []
    self._sender_tasks: List[asyncio.Task] = []
    self._receiver_reports: Dict[str, RtcpReceiverReport] = {}

    self.messaging_channel_ready_event = asyncio.Event()
    self.connection_attempted_event = asyncio.Event()
    self.connection_stopped_event = asyncio.Event()
    self.gathering_complete_event = asyncio.Event()

    self.peer_connection.on_state_change = self._on_connectionstatechange
    self.peer_connection.on_gathering_state_change = self._on_gatheringstatechange
    self.peer_connection.on_data_channel = self._on_incoming_datachannel

    self.logger = logging.getLogger("WebRTCStream")

  def _log_debug(self, msg: Any, *args):
    self.logger.debug(f"{type(self)}() {msg}", *args)

  # -- tracks and channels

  def _add_sender(self, producer_track: Any, mid: str, payload_type: int):
    kind = producer_track.kind
    # the packetizer, sender reports, NACK responder and PLI handler are set up natively
    track = self.peer_connection.add_send_track(kind, mid, payload_type, getattr(producer_track, "id", kind))
    name = kind
    if kind == "video":
      name, _ = parse_video_track_id(producer_track.id)
      track.on_keyframe_request = producer_track.request_keyframe
    assert track.ssrc is not None
    track.on_rtcp = functools.partial(self._update_receiver_report, name, track.ssrc)
    self._senders.append((track, producer_track))

  def _add_messaging_channel(self, channel: Optional[DataChannel] = None):
    if channel is None:
      channel = self.peer_connection.create_data_channel("data")
    self.messaging_channel = channel

    def on_message(message: Union[bytes, str]):
      for handler in list(self.incoming_message_handlers):
        handler(message)

    channel.on_message = on_message
    channel.on_open = self.messaging_channel_ready_event.set
    channel.on_closed = self.connection_stopped_event.set
    if channel.is_open():
      self.messaging_channel_ready_event.set()

  # -- libdatachannel callbacks

  def _on_connectionstatechange(self, state: str):
    self._log_debug("connection state is %s", state)
    if state in ("connected", "failed"):
      self.connection_attempted_event.set()
    if state in ("disconnected", "closed", "failed"):
      self.connection_stopped_event.set()

  def _on_gatheringstatechange(self, state: str):
    self._log_debug("gathering state is %s", state)
    if state == "complete":
      self.gathering_complete_event.set()

  def _on_incoming_datachannel(self, channel: DataChannel):
    self._log_debug("got data channel: %s", channel.label)
    if channel.label == "data" and self.messaging_channel is None:
      self._add_messaging_channel(channel)

  def _update_receiver_report(self, name: str, ssrc: int, message: bytes) -> None:
    for report in _decode_receiver_reports(message):
      if report.ssrc == ssrc:
        self._receiver_reports[name] = report

  # -- public api

  def has_incoming_video_track(self, camera_type: str) -> bool:
    return camera_type in self.incoming_camera_tracks

  def has_incoming_audio_track(self) -> bool:
    return len(self.incoming_audio_tracks) > 0

  def has_messaging_channel(self) -> bool:
    return self.messaging_channel is not None

  def get_incoming_video_track(self, camera_type: str) -> Track:
    """A libdatachannel H264 receive track: Track.on_frame: fn(annexb_access_unit, rtp_timestamp), Track.request_keyframe()."""
    assert camera_type in self.incoming_camera_tracks, "Video tracks are not enabled on this stream"
    assert self.is_started, "Stream must be started"
    return self.incoming_camera_tracks[camera_type]

  def get_incoming_audio_track(self) -> Track:
    """A libdatachannel Opus receive track: Track.on_frame: fn(opus_packet, rtp_timestamp)."""
    assert len(self.incoming_audio_tracks) > 0, "Audio tracks are not enabled on this stream"
    assert self.is_started, "Stream must be started"
    return self.incoming_audio_tracks[0]

  def get_messaging_channel(self) -> DataChannel:
    assert self.messaging_channel is not None, "Messaging channel is not enabled on this stream"
    assert self.is_started, "Stream must be started"
    return self.messaging_channel

  def get_receiver_report_stats(self) -> Dict[str, RtcpReceiverReport]:
    """The remote's latest receiver report per outgoing track, keyed by camera type ("audio" for the audio track)."""
    return dict(self._receiver_reports)

  def set_message_handler(self, message_handler: MessageHandler):
    self.incoming_message_handlers.append(message_handler)

  @property
  def is_started(self) -> bool:
    return not self.peer_connection.is_closed() and \
           self.peer_connection.local_description() is not None and \
           self.peer_connection.remote_description() is not None

  @property
  def is_connected_and_ready(self) -> bool:
    return self.peer_connection.state() == "connected" and \
           (not self.expects_messaging_channel or self.messaging_channel_ready_event.is_set())

  async def _wait_for_gathering_complete(self):
    if self.peer_connection.gathering_state() != "complete":
      await self.gathering_complete_event.wait()

  async def _send_track_loop(self, track: Track, producer_track: Any):
    while True:
      if not track.is_open():
        await asyncio.sleep(0.01)
        continue

      try:
        packet = await producer_track.recv()
        data = bytes(packet)
        if data:
          track.send_frame(data, int(packet.pts or 0))
      except asyncio.CancelledError:
        raise
      except Exception:
        self.logger.exception("Error in send track loop for track %s", getattr(producer_track, "id", producer_track.kind))
        self.connection_stopped_event.set()
        break

  async def wait_for_connection(self):
    assert self.is_started
    await self.connection_attempted_event.wait()
    if self.peer_connection.state() != "connected":
      raise ValueError("Connection failed.")
    if self.expects_messaging_channel:
      await self.messaging_channel_ready_event.wait()
    for track, producer_track in self._senders:
      self._sender_tasks.append(asyncio.create_task(self._send_track_loop(track, producer_track)))

  async def wait_for_disconnection(self):
    assert self.is_connected_and_ready, "Stream is not connected/ready yet (make sure wait_for_connection was awaited)"
    await self.connection_stopped_event.wait()

  async def stop(self):
    for task in self._sender_tasks:
      task.cancel()
    for task in self._sender_tasks:
      with contextlib.suppress(asyncio.CancelledError):
        await task
    self._sender_tasks.clear()
    # no callbacks run once this starts; the blocking part (graceful SCTP shutdown) runs off the loop
    await self.peer_connection.aclose()
    self.messaging_channel = None
    self.incoming_camera_tracks.clear()
    self.incoming_audio_tracks.clear()
    self._senders.clear()
    self._receiver_reports.clear()

  @abc.abstractmethod
  async def start(self) -> RTCSessionDescription:
    raise NotImplementedError


class WebRTCOfferStream(WebRTCBaseStream):
  def __init__(self, session_provider: ConnectionProvider, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.session_provider = session_provider

  async def start(self) -> RTCSessionDescription:
    # receive tracks are named by their mid: the camera type, or "audio"
    for camera_type in self.expected_incoming_camera_types:
      self.incoming_camera_tracks[camera_type] = self.peer_connection.add_recv_track("video", camera_type, PAYLOAD_TYPES["video"])
    if self.expected_incoming_audio:
      self.incoming_audio_tracks.append(self.peer_connection.add_recv_track("audio", "audio", PAYLOAD_TYPES["audio"]))
    for i, producer_track in enumerate(self.outgoing_video_tracks + self.outgoing_audio_tracks):
      self._add_sender(producer_track, f"send{i}", PAYLOAD_TYPES[producer_track.kind])
    if self.should_add_data_channel:
      self._add_messaging_channel()

    self.peer_connection.set_local_description("offer")
    await self._wait_for_gathering_complete()
    offer_sdp, _ = _description(self.peer_connection.local_description())

    streaming_offer = StreamingOffer(
      sdp=offer_sdp,
      video=list(self.expected_incoming_camera_types),
    )
    remote_answer = await self.session_provider(streaming_offer)
    self.peer_connection.set_remote_description(remote_answer.sdp, "answer")

    answer_sdp, answer_type = _description(self.peer_connection.remote_description())
    return RTCSessionDescription(answer_sdp, answer_type)


class WebRTCAnswerStream(WebRTCBaseStream):
  def __init__(self, session: RTCSessionDescription, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.session = session

  def _add_offered_tracks(self, offered_media: List[Tuple[str, str, str, Dict[int, str]]]):
    used_mids: Set[str] = set()

    def claim(kind: str, directions: Tuple[str, ...]) -> Optional[Tuple[str, int]]:
      """The next unclaimed media section of the offer with this kind, direction and our codec: (mid, payload type)."""
      for offered_kind, mid, direction, codecs in offered_media:
        if offered_kind != kind or mid in used_mids or direction not in directions:
          continue
        for payload_type, codec in codecs.items():
          if codec.upper() == CODECS[kind]:
            used_mids.add(mid)
            return mid, payload_type
      return None

    # producer tracks take the sections the remote wants to receive, in order
    for producer_track in self.outgoing_video_tracks + self.outgoing_audio_tracks:
      claimed = claim(producer_track.kind, RECEIVING)
      if claimed is None:
        raise ValueError(f"Remote SDP does not offer to receive {CODECS[producer_track.kind]} {producer_track.kind}")
      self._add_sender(producer_track, *claimed)

    if self.expected_incoming_audio and (claimed := claim("audio", SENDING)) is not None:
      self.incoming_audio_tracks.append(self.peer_connection.add_recv_track("audio", *claimed))

  async def start(self) -> RTCSessionDescription:
    assert self.peer_connection.remote_description() is None, "Connection already established"

    offer = parse_sdp(self.session.sdp)
    self.expects_messaging_channel = offer["has_application"]
    self.peer_connection.set_remote_description(self.session.sdp, "offer")
    # no await in between: our tracks must take over the ones the offer created before those are dispatched
    self._add_offered_tracks(offer["media"])

    self.peer_connection.set_local_description("answer")
    await self._wait_for_gathering_complete()

    answer_sdp, answer_type = _description(self.peer_connection.local_description())
    return RTCSessionDescription(answer_sdp, answer_type)
