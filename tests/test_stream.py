#!/usr/bin/env python3

import asyncio
import re

import pytest

from libdatachannel import parse_sdp

from teleoprtc.builder import WebRTCOfferBuilder, WebRTCAnswerBuilder
from teleoprtc.info import parse_info_from_offer
from teleoprtc.stream import RTCSessionDescription
from teleoprtc.tracks import TiciVideoStreamTrack


class OfferCapture:
  def __init__(self):
    self.offer = None

  async def __call__(self, offer):
    self.offer = offer
    raise Exception("Offer captured")


class DummyH264VideoStreamTrack(TiciVideoStreamTrack):
  kind = "video"

  async def recv(self):
    raise NotImplementedError()


@pytest.mark.asyncio
class TestOfferStream:
  async def test_offer_stream_sdp_recvonly_audio(self):
    capture = OfferCapture()
    builder = WebRTCOfferBuilder(capture)
    builder.offer_to_receive_audio_stream()
    stream = builder.stream()

    try:
      _ = await stream.start()
    except Exception:
      pass
    finally:
      await stream.stop()

    info = parse_info_from_offer(capture.offer.sdp)
    assert info.expected_audio_track
    assert not info.incoming_audio_track

  async def test_offer_stream_sdp_channel(self):
    capture = OfferCapture()
    builder = WebRTCOfferBuilder(capture)
    builder.add_messaging()
    stream = builder.stream()

    try:
      _ = await stream.start()
    except Exception:
      pass
    finally:
      await stream.stop()

    info = parse_info_from_offer(capture.offer.sdp)
    assert info.incoming_datachannel


@pytest.mark.asyncio
class TestAnswerStream:
  async def test_codec_preference(self):
    offer_sdp = """v=0
o=- 3910274679 3910274679 IN IP4 0.0.0.0
s=-
t=0 0
a=group:BUNDLE 0
a=msid-semantic:WMS *
m=video 1337 UDP/TLS/RTP/SAVPF 97 98 99 100 101 102
c=IN IP4 0.0.0.0
a=recvonly
a=mid:0
a=msid:34803878-98f8-4245-b45c-f773e5f926df 881dbc20-356a-499c-b4e8-695303bb901d
a=rtcp:9 IN IP4 0.0.0.0
a=rtcp-mux
a=ssrc-group:FID 1303546896 3784011659
a=ssrc:1303546896 cname:a59185ac-c115-48d3-b39b-db7d615a6966
a=ssrc:3784011659 cname:a59185ac-c115-48d3-b39b-db7d615a6966
a=rtpmap:97 VP8/90000
a=rtcp-fb:97 nack
a=rtcp-fb:97 nack pli
a=rtcp-fb:97 goog-remb
a=rtpmap:99 H264/90000
a=rtcp-fb:99 nack
a=rtcp-fb:99 nack pli
a=rtcp-fb:99 goog-remb
a=fmtp:99 level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42001f
a=ice-ufrag:1234
a=ice-pwd:1234
a=fingerprint:sha-256 15:F3:F0:23:67:44:EE:2C:AA:8C:D9:50:95:26:42:7C:67:EA:1F:D2:92:C5:97:01:7B:2E:57:C9:A3:13:00:4A
a=setup:actpass"""

    builder = WebRTCAnswerBuilder(offer_sdp)
    builder.add_video_stream("road", DummyH264VideoStreamTrack("road", 0.05))
    stream = builder.stream()
    try:
      answer = await stream.start()

      codecs = next(codecs for kind, _, _, codecs in parse_sdp(answer.sdp)["media"] if kind == "video")
      assert list(codecs.values())[0] == "H264"
    finally:
      await stream.stop()

  async def test_fail_if_preferred_codec_not_in_offer(self):
    offer_sdp = """v=0
o=- 3910274679 3910274679 IN IP4 0.0.0.0
s=-
t=0 0
a=group:BUNDLE 0
a=msid-semantic:WMS *
m=video 1337 UDP/TLS/RTP/SAVPF 97 98 99 100 101 102
c=IN IP4 0.0.0.0
a=recvonly
a=mid:0
a=msid:34803878-98f8-4245-b45c-f773e5f926df 881dbc20-356a-499c-b4e8-695303bb901d
a=rtcp:9 IN IP4 0.0.0.0
a=rtcp-mux
a=ssrc-group:FID 1303546896 3784011659
a=ssrc:1303546896 cname:a59185ac-c115-48d3-b39b-db7d615a6966
a=ssrc:3784011659 cname:a59185ac-c115-48d3-b39b-db7d615a6966
a=rtpmap:97 VP8/90000
a=rtcp-fb:97 nack
a=rtcp-fb:97 nack pli
a=rtcp-fb:97 goog-remb
a=ice-ufrag:1234
a=ice-pwd:1234
a=fingerprint:sha-256 15:F3:F0:23:67:44:EE:2C:AA:8C:D9:50:95:26:42:7C:67:EA:1F:D2:92:C5:97:01:7B:2E:57:C9:A3:13:00:4A
a=setup:actpass"""

    builder = WebRTCAnswerBuilder(offer_sdp)
    builder.add_video_stream("road", DummyH264VideoStreamTrack("road", 0.05))
    stream = builder.stream()

    try:
      with pytest.raises(ValueError):
        _ = await stream.start()
    finally:
      await stream.stop()

  async def test_multi_track(self):
    offer_sdp = """v=0
o=- 1 1 IN IP4 0.0.0.0
s=-
t=0 0
a=group:BUNDLE 0 1
m=video 9 UDP/TLS/RTP/SAVPF 99
c=IN IP4 0.0.0.0
a=recvonly
a=mid:0
a=rtpmap:99 H264/90000
a=ice-ufrag:1234
a=ice-pwd:1234
a=fingerprint:sha-256 15:F3:F0:23:67:44:EE:2C:AA:8C:D9:50:95:26:42:7C:67:EA:1F:D2:92:C5:97:01:7B:2E:57:C9:A3:13:00:4A
a=setup:actpass
m=video 9 UDP/TLS/RTP/SAVPF 99
c=IN IP4 0.0.0.0
a=recvonly
a=mid:1
a=rtpmap:99 H264/90000
a=ice-ufrag:1234
a=ice-pwd:1234
a=fingerprint:sha-256 15:F3:F0:23:67:44:EE:2C:AA:8C:D9:50:95:26:42:7C:67:EA:1F:D2:92:C5:97:01:7B:2E:57:C9:A3:13:00:4A
a=setup:actpass"""

    builder = WebRTCAnswerBuilder(offer_sdp)
    builder.add_video_stream("road", DummyH264VideoStreamTrack("road", 0.05))
    builder.add_video_stream("wideRoad", DummyH264VideoStreamTrack("wideRoad", 0.05))
    stream = builder.stream()
    try:
      answer = await stream.start()

      assert [(kind, mid, direction) for kind, mid, direction, _ in parse_sdp(answer.sdp)["media"]] == \
             [("video", "0", "sendonly"), ("video", "1", "sendonly")]
      video_ssrcs = set(re.findall(r"^a=ssrc:(\d+) cname:", answer.sdp, re.M))
      assert len(video_ssrcs) == 2
    finally:
      await stream.stop()

  async def test_waits_for_offered_datachannel_only(self):
    # the remote sends media we do not consume, and announces a data channel: only the channel is waited for
    offer_sdp = """v=0
o=- 3910274679 3910274679 IN IP4 0.0.0.0
s=-
t=0 0
a=group:BUNDLE 0 1
m=video 9 UDP/TLS/RTP/SAVPF 97
c=IN IP4 0.0.0.0
a=sendonly
a=mid:0
a=rtpmap:97 VP8/90000
a=ice-ufrag:1234
a=ice-pwd:1234
a=fingerprint:sha-256 15:F3:F0:23:67:44:EE:2C:AA:8C:D9:50:95:26:42:7C:67:EA:1F:D2:92:C5:97:01:7B:2E:57:C9:A3:13:00:4A
a=setup:actpass
m=application 9 UDP/DTLS/SCTP webrtc-datachannel
c=IN IP4 0.0.0.0
a=sendrecv
a=mid:1
a=sctp-port:5000"""

    stream = WebRTCAnswerBuilder(offer_sdp).stream()
    try:
      assert not stream.expects_messaging_channel
      await stream.start()
      assert stream.expects_messaging_channel
      assert not stream.has_incoming_audio_track() and not stream.has_messaging_channel()
    finally:
      await stream.stop()

  async def test_audio_directions(self):
    offer_sdp = """v=0
o=- 1 1 IN IP4 0.0.0.0
s=-
t=0 0
a=group:BUNDLE 0 1
m=audio 9 UDP/TLS/RTP/SAVPF 111
c=IN IP4 0.0.0.0
a=sendonly
a=mid:0
a=rtpmap:111 opus/48000/2
a=ice-ufrag:1234
a=ice-pwd:1234
a=fingerprint:sha-256 15:F3:F0:23:67:44:EE:2C:AA:8C:D9:50:95:26:42:7C:67:EA:1F:D2:92:C5:97:01:7B:2E:57:C9:A3:13:00:4A
a=setup:actpass
m=audio 9 UDP/TLS/RTP/SAVPF 109
c=IN IP4 0.0.0.0
a=recvonly
a=mid:1
a=rtpmap:109 opus/48000/2
a=ice-ufrag:1234
a=ice-pwd:1234
a=fingerprint:sha-256 15:F3:F0:23:67:44:EE:2C:AA:8C:D9:50:95:26:42:7C:67:EA:1F:D2:92:C5:97:01:7B:2E:57:C9:A3:13:00:4A
a=setup:actpass"""

    # our audio goes to the section the remote receives on, theirs comes from the one it sends on
    builder = WebRTCAnswerBuilder(offer_sdp)
    builder.add_audio_stream(PacketSource("audio", 960))
    builder.offer_to_receive_audio_stream()
    stream = builder.stream()
    try:
      answer = await stream.start()
      assert [(kind, mid, direction, list(codecs)) for kind, mid, direction, codecs in parse_sdp(answer.sdp)["media"]] == \
             [("audio", "0", "recvonly", [111]), ("audio", "1", "sendonly", [109])]
      assert stream.has_incoming_audio_track()
    finally:
      await stream.stop()

    # nothing to send our audio to
    builder = WebRTCAnswerBuilder(offer_sdp.replace("a=recvonly", "a=sendonly"))
    builder.add_audio_stream(PacketSource("audio", 960))
    stream = builder.stream()
    try:
      with pytest.raises(ValueError):
        await stream.start()
    finally:
      await stream.stop()


class Packet:
  def __init__(self, data: bytes, pts: int):
    self.data, self.pts = data, pts

  def __bytes__(self) -> bytes:
    return self.data


class PacketSource:
  """An audio producer track: 50 opaque "Opus" packets per second."""
  def __init__(self, track_id: str, pts_step: int):
    self.kind, self.id, self.pts_step, self.n = "audio", track_id, pts_step, 0

  async def recv(self):
    await asyncio.sleep(0.02)
    self.n += 1
    return Packet(bytes([self.n % 256]) * 80, self.n * self.pts_step)


class FrameSource(TiciVideoStreamTrack):
  """Sends Annex B access units at 50 fps and counts keyframe requests."""
  def __init__(self, camera_type: str):
    super().__init__(camera_type, 0.02)
    self.n = 0
    self.keyframe_requests = 0

  def request_keyframe(self) -> None:
    self.keyframe_requests += 1

  async def recv(self):
    await asyncio.sleep(0.02)
    self.n += 1
    # larger than the MTU, and no zero bytes in the payload, so it never contains a start code
    return Packet(b"\x00\x00\x00\x01\x65" + bytes((self.n + j) % 255 + 1 for j in range(3000)), self.n * 1800)


async def wait_until(cond, timeout: float = 10):
  async def poll():
    while not cond():
      await asyncio.sleep(0.01)
  await asyncio.wait_for(poll(), timeout)


@pytest.mark.asyncio
class TestLoopback:
  async def test_offer_to_answer(self):
    # the bridge / face_detection side (offerer) against the webrtcd side (answerer), in one process over loopback
    sources = {camera: FrameSource(camera) for camera in ("road", "driver")}
    answer_streams = []

    async def provider(offer):
      assert offer.video == ["road", "driver"]
      builder = WebRTCAnswerBuilder(offer.sdp)
      for camera, source in sources.items():
        builder.add_video_stream(camera, source)
      builder.add_audio_stream(PacketSource("device-mic", 960))
      builder.offer_to_receive_audio_stream()
      answer_stream = builder.stream()
      answer_streams.append(answer_stream)
      answer = await answer_stream.start()
      return RTCSessionDescription(answer.sdp, answer.type)

    builder = WebRTCOfferBuilder(provider)
    builder.offer_to_receive_video_stream("road")
    builder.offer_to_receive_video_stream("driver")
    builder.offer_to_receive_audio_stream()
    builder.add_audio_stream(PacketSource("operator-mic", 960))
    builder.add_messaging()
    offer_stream = builder.stream()
    try:
      answer = await offer_stream.start()
      assert answer.type == "answer"
      answer_stream, = answer_streams
      to_answer, to_offer = [], []
      offer_stream.set_message_handler(to_offer.append)
      answer_stream.set_message_handler(to_answer.append)

      await asyncio.wait_for(asyncio.gather(offer_stream.wait_for_connection(), answer_stream.wait_for_connection()), 10)
      assert offer_stream.is_connected_and_ready and answer_stream.is_connected_and_ready
      assert answer_stream.has_messaging_channel()

      # messaging, both ways
      big = bytes(range(256)) * 4096  # 1 MiB, above the 256 KiB default
      offer_stream.get_messaging_channel().send("ping")
      offer_stream.get_messaging_channel().send(big)
      answer_stream.get_messaging_channel().send(b"pong")
      await wait_until(lambda: len(to_answer) == 2 and len(to_offer) == 1)
      assert to_answer == ["ping", big]
      assert to_offer == [b"pong"]

      # video: each camera arrives on its own track, depacketized, with 90 kHz timestamps from the source's pts
      frames = {camera: [] for camera in sources}
      for camera in sources:
        track = offer_stream.get_incoming_video_track(camera)
        track.on_frame = lambda data, ts, camera=camera: frames[camera].append((data, ts))
      await wait_until(lambda: all(len(f) >= 10 for f in frames.values()))
      for received in frames.values():
        assert all(len(data.split(b"\x65", 1)[1]) == 3000 for data, _ in received)
        timestamps = [ts for _, ts in received]
        assert all((b - a) % (1 << 32) == 1800 for a, b in zip(timestamps, timestamps[1:], strict=False))

      # audio, both ways: one Opus packet per frame, with 48 kHz timestamps from the source's pts
      for receiver in (offer_stream, answer_stream):
        packets = []
        receiver.get_incoming_audio_track().on_frame = lambda data, ts, packets=packets: packets.append((data, ts))
        await wait_until(lambda packets=packets: len(packets) >= 10)
        assert all(len(data) == 80 and len(set(data)) == 1 for data, _ in packets)
        timestamps = [ts for _, ts in packets]
        assert all((b - a) % (1 << 32) == 960 for a, b in zip(timestamps, timestamps[1:], strict=False))

      # keyframe requests reach the right producer, and receiver reports are collected per outgoing track
      offer_stream.get_incoming_video_track("driver").request_keyframe()
      await wait_until(lambda: sources["driver"].keyframe_requests > 0)
      await wait_until(lambda: set(answer_stream.get_receiver_report_stats()) == {*sources, "audio"})
      await wait_until(lambda: set(offer_stream.get_receiver_report_stats()) == {"audio"})

      # the remote going away is observed
      await answer_stream.stop()
      await asyncio.wait_for(offer_stream.connection_stopped_event.wait(), 10)
    finally:
      await offer_stream.stop()
      for s in answer_streams:
        await s.stop()
