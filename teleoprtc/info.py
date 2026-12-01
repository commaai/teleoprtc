import dataclasses

from libdatachannel import parse_sdp


@dataclasses.dataclass
class StreamingMediaInfo:
  n_expected_camera_tracks: int
  expected_audio_track: bool
  incoming_audio_track: bool
  incoming_datachannel: bool


def parse_info_from_offer(sdp: str) -> StreamingMediaInfo:
  """
  helper function to parse info about outgoing and incoming streams from an offer sdp
  """
  desc = parse_sdp(sdp)
  n_video = 0
  expected_audio_track = False
  incoming_audio_track = False
  incoming_datachannel = desc["has_application"]

  for kind, _, direction, _ in desc["media"]:
    if kind == "video" and direction in ("recvonly", "sendrecv"):
      n_video += 1
    elif kind == "audio":
      if direction in ("recvonly", "sendrecv"):
        expected_audio_track = True
      if direction in ("sendonly", "sendrecv"):
        incoming_audio_track = True

  return StreamingMediaInfo(n_video, expected_audio_track, incoming_audio_track, incoming_datachannel)
