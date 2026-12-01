# ExteplayerService

ExteplayerService is a small Enigma2 SystemPlugin that registers service type
`5003` and delegates playback to `exteplayer3`.

Most behavior is implemented in Python. The native extension only adapts the
Enigma2 service interfaces, EPG objects, events, and Pango subtitle output.

## Usability
This is an early phase of development. Testing, patches and feedback are welcome.

## Features

- Per-playback exteplayer3 argument vectors, passed without a shell.
- Pause, resume, seek, fast-forward, duration, and position reporting.
- Audio and subtitle track discovery and selection.
- Read-only chapter marks exposed through Enigma2's cue-sheet interface.
- Text subtitle messages read from exteplayer3 and forwarded to Enigma2.
- Now/next EPG lookup when the caller supplies an existing service reference.
- Movie-list action and a small availability/debug screen.

Seek controls become available once exteplayer3 reports a positive duration for
a local file or network stream. Streams with no known duration remain unseekable.

The plugin does not inspect subtitle files, parse SRT files, explore HLS master
playlists, replace ServiceMP3, or support GstPlayer.

## Python API

```python
from Plugins.SystemPlugins.ExteplayerService import makeServiceReference

ref = makeServiceReference(
		"https://example.invalid/live.m3u8",
		["-u", "Example client", "-a", "1"],
)
session.nav.playService(ref)
```

The executable and URL are not part of `argv`. The actual process vector is:

```text
exteplayer3 URL argv[0] argv[1] ...
```

Each argument must be a string without NUL characters. Arguments are passed as
individual `exec` vector elements and are never interpreted by a shell.

To retain SID/TSID/ONID information for EPG lookup, pass the original service:

```python
ref = makeServiceReference(url, arguments, base_ref=original_ref)
```

EPG requires an EPG-enabled native build and matching events already present in
Enigma2's EPG cache; supplying a reference does not import EPG data.
The playing service's `info().getEvent(0)` and `getEvent(1)` return cached now
and next events after player startup. Static information from
`eServiceCenter.getInstance().info(ref).getEvent(ref, timestamp)` queries the
EPG cache directly for URI references, including runtime tokens and HTTP
requests. Its second argument is a Unix timestamp (`-1` for now), not a
now/next selector.

References created by this API are runtime-only and one-shot. Playback consumes
the associated request, so they must not be saved in bouquets or reused.

## Global Player Defaults

The optional `/etc/exteplayer3.conf` file supplies player arguments, executable
search directories, and environment overrides for all playback requests,
including direct file/URL paths. It is read as UTF-8 at each playback request's
consumption, so changes apply without restarting Enigma.

```text
# One command-line option per line, including its leading dash
-u Example client
-a 1

[dirs]
/opt/custom player/bin
/usr/local/bin

[env]
MY_VARIABLE a literal value
EMPTY_VARIABLE

[parameters]
-v
```

The initial section is `[parameters]`, so its header may be omitted. Headers
must occupy the whole line and can be repeated. Blank lines and full-line `#`
comments are ignored. Surrounding whitespace is trimmed. Quotes, inline `#`
characters, variables, and shell expressions are literal, not interpreted.

In `[parameters]`, use `name value` for an option with a value, or just `name`
for a flag. The first whitespace separates the option name from its value,
whose internal spaces are preserved.

In `[dirs]`, list one directory per line. The first containing an executable
regular file named `exteplayer3` is selected; otherwise the existing Enigma2
`$bindir/exteplayer3` path is used (normally `/usr/bin/exteplayer3`).

In `[env]`, use `NAME VALUE` or `NAME` for an empty value. The first whitespace
separates the name from the value, whose internal spaces are preserved. Names
must start with an ASCII letter or underscore and contain only ASCII letters,
digits, and underscores. Later entries for a name override earlier ones. The
player inherits Enigma2's environment with these overrides applied only to the
child, using `/usr/bin/env` without a shell; this executable is required when
overrides are present. Settings-screen detection uses the same binary and
environment. When overrides are present, the player path cannot contain `=`,
because `env` would interpret it as another environment assignment.

Global entries are prepended to the caller's arguments. If a global option name
exactly matches a caller argument element, all global entries for that name are
omitted. Pass caller options and values as separate elements (for example
`["-u", "Caller client"]`); attached values, grouped short flags, and option
aliases are not normalized. Other repeated global entries retain their file
order. Caller arguments are never changed.

A missing file is normal. Other read/decoding errors, NUL characters, unknown or
malformed sections, invalid environment names, or invalid option names are
reported through the plugin's traceback logging, and the entire config is
ignored for that request. Option names must start with a dash and cannot be
just `-` or `--`; supported options and their value requirements remain the
responsibility of exteplayer3. The settings screen can create this file when
saving non-default options and preserves the other sections when saving.

### Settings Screen

Open **ExteplayerService** from the plugin menu to edit common global player
options. The screen reads the config when opened, displays a description for
the selected option, and keeps player detection and debug logging available.
Green saves; Red cancels without changing the player config.

| Option | Setting | Default |
| --- | --- | --- |
| `-b` | Linux DVB output buffer size in MB | `0` |
| `-a` | AAC software decoding: None, AAC, AAC LATM, Both | None (`0`) |
| `-j` | AAC/DTS PTS dejitter threshold in ms; `0` disables | `200` |
| `-Q` | HLS/DASH quality: Auto, Lowest, Highest | Auto (`0`) |
| `-D` | Keep only default HLS audio renditions | Disabled (`0`) |
| `-M` | H.264 resolution limit: Disabled, 720p, 1080p, 1440p | Disabled (`0x0`) |
| `-e`, `-3`, `-d`, `-m` | EAC3, AC3, DTS, MP3 software decoding | Disabled (absent) |
| `-A`, `-V`, `-U` | AMR, VORBIS, OPUS software decoding | Disabled (`0`) |
| `-w` | WMA2 and WMA/PRO software decoding | Disabled (absent) |
| `-l` | LPCM injection instead of WAV PCM | Disabled (absent) |
| `-s` | Stereo downmix for software-decoded audio | Disabled (absent) |
| `-r` | Direct PCM injection without software decoding/resampling | Disabled (absent) |
| `--dts-ac3`, `--truehd-ac3` | DTS or TrueHD/MLP transcoding to AC3 5.1 | Disabled (absent) |
| `--dts-eac3`, `--truehd-eac3` | DTS or TrueHD/MLP transcoding to E-AC-3 5.1 | Disabled (absent) |
| `--heaac-aaclc` | HE-AAC transcoding to AAC-LC (not software-decoded AAC) | Disabled (absent) |
| `-4` | FLV-to-MPEG4 converter | Disabled (`0`) |
| `-T` | HTTP timeout in ms | `10000` |
| `-n` | RTMP implementation: Auto, Native/FFmpeg, librtmp | Auto (`0`) |

Buffer size, dejitter threshold, and timeout accept non-negative integers.
Resolution presets use `1280x720`, `1920x1080`, and `2560x1440`. Transcoding
toggles are independent; enabling one does not automatically change any other
option, including DTS software decoding.

Save removes default-valued known options and collapses repeated known options
to one selected non-default value. The last occurrence determines the displayed
value when opening the screen. Invalid or unsupported known values are visibly
marked and preserved unless explicitly replaced; this includes custom resolution
limits outside the presets. Invalid numeric fields can be edited directly.

Unknown options, comments, blank lines, and unedited invalid entries are preserved
verbatim. Save re-reads the file to retain external changes to unknown content;
screen selections take precedence for known options. Writes use atomic
replacement and preserve existing file permissions. Read/write errors are shown
without closing the screen or saving debug changes. A failed initial read blocks
saving; fix the file and reopen the screen. Saving defaults to a missing file
does not create an empty file. Successful changes apply to subsequent playback
requests; running players are unaffected.

## Player Control and Feedback

Use `getController(ref)` with a reference returned by `makeServiceReference()`
to send player commands and subscribe to parsed JSON response keys:

```python
from Plugins.SystemPlugins.ExteplayerService import makeServiceReference, getController

ref = makeServiceReference("https://example.invalid/live.m3u8")
controller = getController(ref)

def on_response(key, value):
	print(key, value)

def on_started(key, value):
	if value.get("sts") == 0:
		controller.sendCommand("j")

controller.subscribe("J", on_response)
controller.subscribe("PLAYBACK_LENGTH", on_response)
controller.subscribe("PLAYBACK_PLAY", on_started)
session.nav.playService(ref)
```

`sendCommand(command)` writes the supplied string to player stdin, appending a
newline only when missing. It returns `0` when accepted and `-1` before launch,
while stopping, or after closure. Commands are not queued. Empty commands, NUL
characters, and non-string inputs are rejected. The command must be supported
by the installed exteplayer3; successful writing does not imply player success.

`subscribe(key, callback)` accepts any JSON key, including keys unknown to the
plugin. Each callback receives `(key, value)` after built-in handling, with a
shared parsed value. Treat values as read-only: mutations are visible to later
callbacks. All keys in multi-key messages are dispatched.
Duplicate subscriptions are ignored. Remove a subscription using
`controller.unsubscribe("J", on_response)`; removal is idempotent. Callback
exceptions are reported without stopping other subscribers or player updates.

Register subscriptions before playback to receive startup responses. Previously
received messages are not replayed, and polling may produce responses with the
same key: subscriptions do not correlate a response to a particular command.
All control operations and callbacks run on Enigma's main thread. Callbacks must
not block; they may send commands or unsubscribe.

Each controller belongs to one playback request. Lookup remains available after
the request token is consumed while the request, engine, or caller retains the
controller. Launch failure, process exit, or service closure clears subscriptions
and permanently closes the controller. Graceful stop rejects new commands but
still delivers final responses until process exit. Subscribing after closure
raises `RuntimeError`. `getController()` returns `None` for direct media references,
HTTP requests, and unknown tokens; controllers are not serialized.

Service closure releases controllers and bridge callbacks immediately, but
retains the player console until Enigma2 has reaped the child and reported its
exit. Stop sends `q` and allows up to three seconds for graceful shutdown. On
timeout, the player process group receives SIGKILL without disabling the console's
pipe watchers, so forced exits are also reaped without blocking the main thread.

## Space Controllers

Named spaces let a controller be created and subscribed before a persistent HTTP
reference is played, including a reference loaded from a bouquet:

```python
from enigma import eServiceReference
from Plugins.SystemPlugins.ExteplayerService import (
	SERVICE_TYPE, getControllerBySpace, makeRequestUrl, releaseControllerBySpace,
)

controller = getControllerBySpace("living-room")
controller.subscribe("J", on_response)
path = makeRequestUrl("https://example.invalid/live.m3u8", space="living-room")
ref = eServiceReference(SERVICE_TYPE, 0, path)
session.nav.playService(ref)

# Once playback has started, controller.sendCommand("j") requests position.
# When the controller is no longer needed, releaseControllerBySpace("living-room").
```

Space names are case-sensitive and may contain only ASCII letters, digits,
underscores, and hyphens. `None` or an empty space in `makeRequestUrl()` creates
the original URL without a space. Named URLs have the form
`http://exteplayerservice/<space>/<payload>`; the payload remains unchanged.

A space controller and its subscriptions survive players stopping and starting.
Commands go to all running, non-stopping players in that space and return `0`
when at least one accepts the command, or `-1` when none do. Feedback from those
players is combined, without identifying which player produced a response.

The named controller is retained until `releaseControllerBySpace(space)` is
called. Release returns `True` if a controller existed, closes it, clears its
subscriptions, and disconnects it without stopping playback; otherwise it returns
`False`. A later `getControllerBySpace(space)` creates a new controller and
reconnects any players still running. Controllers and subscriptions are runtime
objects and must be created again after Enigma restarts.

## Persistent Bouquet Requests

`makeRequestUrl(url, argv=(), space=None)` returns a reusable
`http://exteplayerservice/XXX` string when no space is supplied. `XXX` is
unpadded URL-safe Base64 of UTF-8 JSON containing exactly
`{"url": "media URL", "argv": ["argument", "argument"]}`. The media URL must be
non-empty, and all strings must be free of NUL characters. Arguments are forwarded
individually to exteplayer3 without shell parsing. No HTTP server is involved.

```python
from enigma import eServiceReference
from Plugins.SystemPlugins.ExteplayerService import SERVICE_TYPE, makeRequestUrl

path = makeRequestUrl("https://example.invalid/live.m3u8", ["-u", "Example client"])
ref = eServiceReference(SERVICE_TYPE, original_ref.flags, path)
for index in range(8):
	ref.setData(index, original_ref.getData(index))
ref.setName(original_ref.getName())
bouquet_entry = "#SERVICE " + ref.toString()
```

Here `original_ref` supplies the existing DVB identity and name. Use `toString()`
for bouquet serialization; do not manually escape the helper's HTTP string.
EPG still requires correct SID/TSID/ONID/namespace fields, matching cached EPG,
and an EPG-enabled native build. Requests survive restarts and use the current
debug setting at playback. Base64 is not encryption: credentials remain readable.
Only use player arguments from trusted sources. Malformed payloads are rejected.

Ordinary type-5003 file/URL paths are also reusable and are forwarded unchanged
to exteplayer3 with any global defaults, for example
`eServiceReference(SERVICE_TYPE, 0, "/media/hdd/movie.ts")`. Reserved request prefixes
retain their semantics; invalid payloads or private tokens never fall back to media.

## Chapters

The playing service's `cueSheet().getCutList()` returns chapter starts reported
by exteplayer3 as sorted, unique `(pts, 2)` tuples (`iCueSheet.cutMark`).
Chapter starts are converted from milliseconds to 90 kHz PTS; the chapter at
time zero is omitted. Chapter ends and titles are not exposed by this interface.

The list is empty until chapters arrive. The plugin accepts unsolicited `c_l`
responses and requests `cl` once after playback starts; it does not poll chapters
or request them when reading the cue sheet. Changed marks emit
`evCuesheetChanged`, and an empty response clears the list. Malformed chapter
responses are logged without replacing the last valid marks.

The returned list is a copy. Chapters are read-only: `setCutList()` and
`setCutListEnable()` leave them unchanged. User bookmarks, resume marks, cut
execution, and `.cuts` file persistence are not supported. Chapter navigation
uses Enigma2's existing seek controls.

## Subtitles

Only subtitle data produced by exteplayer3 is supported. The plugin requests the
player's subtitle list, selects a player track, receives `s_a` timed-text JSON
messages, applies Enigma2's Pango subtitle delay, and forwards the text to the
active Enigma2 subtitle widget. It performs no filesystem subtitle discovery.

## Build

Requirements:

- An Enigma2 SDK providing `enigma2.pc` and headers.
- Python 3 development headers and the matching `python3-config` or
	`python-config` helper.
- Autoconf, Automake, Libtool, pkg-config, and a C++11 compiler.

```sh
./autogen.sh
./configure
make
make check
make install DESTDIR=/path/to/staging
```

For cross builds, set `PKG_CONFIG`, `PKG_CONFIG_PATH`, and `PYTHON_CONFIG` to
the target SDK tools.

### BitBake

The repository root contains recipes for OpenPLi 9.2 and OpenATV:
`exteplayerservice-openpli-9.2.bb` and
`exteplayerservice-openatv.bb`. Copy the appropriate recipe into your
layer's `recipes-exteplayer/exteplayerservice/` directory, then build it with
`bitbake exteplayerservice`. Use only one of the recipes in a build; the
OpenPLi 9.2 recipe uses the older underscore override syntax, while the
OpenATV recipe uses colon overrides. Both recipes use `AUTOREV` to fetch the
latest commit from the `main` branch at build time.

## Compatibility

The Python plugin does not require the `dataclasses` module.

The plugin uses service type `5003`, distinct from ServiceApp's ServiceExtEplayer3
type `5002`. To change it, edit `kServiceType` in `src/native/service.cpp` and
rebuild the native extension. Python's `SERVICE_TYPE` uses the same value.
Existing bouquet references retain their old type and must be updated separately.