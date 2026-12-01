# teleoprtc

Set of abstractions for webRTC communication, used in [openpilot](https://github.com/commaai/openpilot).

Built on [comma-deps-libdatachannel](https://github.com/commaai/dependencies/tree/master/libdatachannel), minimal asyncio bindings for libdatachannel. Every
callback runs on the asyncio loop, so streams must be created (`builder.stream()`) with that loop running.

teleoprtc only decides what goes on the connection: H264 video and Opus audio tracks in either direction, and one
`data` messaging channel. Packetization, RTCP and threading all live in libdatachannel.

# installation

install release version via
```python
pip install teleoprtc
```

install from source for most up to date features via 
```python
pip install "git+https://github.com/commaai/teleoprtc.git"
```

# usage

This package makes it very easy to open connections to your comma device over webrtc. Check out the [examples](https://github.com/commaai/teleoprtc/tree/master/examples)!
