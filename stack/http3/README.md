# http3

HTTP/3 for the Rattle back end. So far its two ends and one part between them: the packets of QUIC version 1 ([RFC 9000](https://www.rfc-editor.org/rfc/rfc9000), [RFC 9001](https://www.rfc-editor.org/rfc/rfc9001)), what HTTP/3 puts on QUIC's streams ([RFC 9114](https://www.rfc-editor.org/rfc/rfc9114), [RFC 9204](https://www.rfc-editor.org/rfc/rfc9204)), and the recovery of lost packets ([RFC 9002](https://www.rfc-editor.org/rfc/rfc9002)). The connection that joins them is missing, so it serves nothing yet. Tracking: [#69](https://github.com/rattle-foundation/rattle/issues/69).

All code here is pure (no sockets, no clocks, no threads, no `unsafe`, only the standard library, [`crypto`](../crypto/README.md) and the Huffman code of [`http2`](../http2/README.md)) so it can be verified in AnTT when moved from `.rs` to `.rt`. Today it is tested, not proved.

## Current scope: packets

| Module | What it does |
|---|---|
| `quic::varint` | Integers of 1, 2, 4 or 8 bytes (RFC 9000 section 16) and a reader that never goes past its bytes |
| `quic::number` | Packet numbers cut to 1 to 4 bytes and found again (section 17.1, Appendix A) |
| `quic::header` | What a datagram holds before any key is used (section 17): Initial, 0-RTT, Handshake, 1-RTT, Retry and Version Negotiation packets, those of other versions, and several packets in one datagram. A bad one is dropped with a reason and never closes a connection, since anyone can send it |
| `quic::frame` | All frame types, 0x00 to 0x1e, both ways (section 19). A frame that breaks a rule is refused with its error code when read and isn't written. `decode_all` also checks which packets a frame may be in and which side may send it |
| `quic::params` | Transport parameters, with their limits and defaults (section 18). Unknown ones are ignored; one sent twice, or a server's own from a client, is refused |
| `quic::protect` | Keys from a secret, sealing and opening packets, header protection, key updates and the tag of a Retry packet (RFC 9001 section 5), with AES-128-GCM and ChaCha20-Poly1305 |

## Current scope: lost packets

| Module | What it does |
|---|---|
| `quic::recovery` | The round-trip time, which packets are lost (three later ones arrived, or 9/8 of a round trip passed), and when to send a probe, for the three packet number spaces and with one timer (RFC 9002 sections 5 and 6). An acknowledgment of a packet that was never sent is refused |
| `quic::congestion` | How much may be in flight: NewReno with slow start, one cut for each round trip with losses or ECN marks, a new start after persistent congestion, and no growth while the program has nothing to send (section 7) |

The caller gives each call the time, sets one timer to `timer()`, and asks `congestion.may_send` before it sends. In one place this does more than the RFC's pseudocode: a client whose only waiting packets are 0-RTT still gets a timer, as section 6.2.2.1 asks, so that it can't wait forever for a server that waits for it.

Left to the caller: what to send again, sending the probes, pacing (`pace` tells the time between two packets), and whether the ECN counts are believable. The packet and time thresholds don't adapt to a path that reorders much.

## Current scope: HTTP/3 on streams

| Module | What it does |
|---|---|
| `qpack` | Header fields compressed (RFC 9204), with the static and the dynamic table. A `Decoder` tells a section that has to wait for entries, one over the size limit, and an error. An `Encoder` never drops an entry that the peer may need, never lets more streams wait than the peer allows, keeps sensitive fields out of the table, and copies a field in steady use before it is dropped |
| `frame` | A reader for each stream: bytes cut anywhere in, DATA handed on as it comes, other frames whole and under a limit. It refuses a frame on the wrong stream or from the wrong side by its head alone, and checks SETTINGS first, GOAWAY and MAX_PUSH_ID. Also the kinds of unidirectional streams |
| `settings` | The SETTINGS frame. Unknown ones are ignored; one sent twice, or of HTTP/2 alone, is refused |
| `message` | Requests, responses and trailers: which fields they must and may have, the order of their frames, `content-length` against the content, interim responses, HEAD and CONNECT. It is strict, against request smuggling. Extended CONNECT (RFC 9220) isn't here |

## Not here yet

| Part | What it needs |
|---|---|
| A connection: TLS handshake, streams, when to acknowledge, limits on key use | The modules above and `tls`. The rules that take a connection's state (stream limits, flow control, connection IDs in use, push IDs) belong there |
| A UDP socket in `server` | A connection. On Windows its loop goes on after a reset: there `recv_from` gives `ConnectionReset` once when an earlier datagram found nobody, in Rattle as in Rust, and the next call waits as usual |
| AES-256-GCM packets | HKDF with SHA-384 in `crypto` |

## Tests

```sh
stack/test.sh http3
```

They check the examples of both RFCs byte for byte: the integers and packet numbers of RFC 9000 Appendix A, and from RFC 9001 Appendix A the client's and the server's Initial packets, the Retry packet, the ChaCha20-Poly1305 packet and the secret after a key update. Every frame type is compared with its bytes, read back, and refused when cut anywhere. Each limit is tested on both sides of its border, each frame in each kind of packet, and a packet with any one bit changed must not open. Random and damaged input must not make a reader panic.

For recovery, each time and window is worked out by hand from RFC 9002, with the example of its section 7.6.3, and 200 simulated transfers over paths that drop up to 70% of the packets must end with each packet acknowledged or lost exactly once.

For QPACK, the whole conversation of RFC 9204 Appendix B comes out the same byte for byte on both sides, and two peers whose streams arrive late and in any order must agree on every section. For HTTP/3, each frame is tried on each stream from each side, streams are cut at every byte, and lists of malformed requests, responses and fields are refused. One request goes through every layer, into a sealed packet and back.

`stack/controls.py http3` plants a bug for each main rule and checks that these tests catch it.

## Fuzzing

```sh
sh fuzz/run.sh frame 1200   # or qpack, packet
```

libFuzzer targets, built with rustc and linked with the libFuzzer of clang (no crate).

| Target | Reads | Checks, besides the absence of a panic |
|---|---|---|
| `frame` | any bytes as the frames of a stream | a stream cut into any pieces gives the same frames and the same end |
| `qpack` | any bytes as QPACK; fields made from them | what is written with the dynamic table reads back |
| `packet` | any bytes as QUIC frames | each frame written and read again is the same |

On Linux (2 vCPUs of an Intel Xeon at 2.20 GHz, rustc 1.90.0, clang 18.1.3), each target ran 5 minutes under libFuzzer (`frame` 4.8 million inputs, `qpack` 0.39 million, `packet` 5.8 million), and nothing was found.
rustc 1.100.1 crashes with the coverage flags of
`run.sh`; `RUSTUP_TOOLCHAIN=1.90.0` works.
