# Playback startup · 2026-12-01

Scope: Bilibili playback path in the device workbench and the root YouTube demo. The Bilibili static prototype, discovery/search/account routes, focus behavior and deployment configuration are unchanged.

- Bilibili starts resolving the source while details, parts and related videos load. Subtitle requests start after the player reports playback. DASH starts at the lowest available compatible tier and can adapt. If DASH fails, the existing MP4 attempt remains; the watch screen provides retry and an official-site link.
- Both local and Flask media handlers use smaller streaming reads. A warm process can reuse a verified, size-limited initialization prefix for the subsequent DASH index request. Signed tokens remain independently verifiable by every worker; prefix cache hits across workers are not guaranteed.
- YouTube warms the IFrame SDK on video intent and creates the playback frame without waiting for the SDK. Embedded playback still obeys browser and YouTube restrictions. Timeout, autoplay blocks and platform errors have retry and official-site options.

## Verification

A paired request using the same public Bilibili video (`BV1or1HzXEi1`) through each version's Flask entry point verified signed DASH manifests and valid HTTP 206 byte ranges.

| Step | Base `0d7baea` | Branch |
| --- | ---: | ---: |
| Resolve play source | 3772 ms | 2842 ms |
| Video initialization / index requests | 819 + 1209 ms | 908 + 1 ms |
| Audio initialization / index requests | 818 + 1041 ms | 1228 + 1 ms |
| Available AVC representations | 301401 bps | 212887 and 301401 bps |

These are one paired network sample and are not browser first-frame times. Requests can overlap; do not add rows into a startup estimate. The branch exposes `Server-Timing` (prefix read/cache or upstream response headers) and per-playback DOM attributes for measuring browser startup. The full browser autoplay experience and production edge routing are not covered by the Flask probe.

Tests: `cd workbench && python3 -m unittest discover -s tests` (16 pass); both updated JavaScript entry points pass syntax checks.

## 2026-12-02 · Waveguide display

YouTube and both Bilibili entry points leave their app background transparent. Cards, controls, menus and the loading stage share the pale lens tint and subtle blur used by Lego OS. Icon backplates and the bottom tutorial strips are hidden with CSS, without touching playback or focus code. Dark pixels from the video or cross-origin YouTube player are controlled by the media provider, not the lens CSS.
