# Printium

Qt desktop printing companion for Parda Manager. The gallery signs in using its
**server code, username, and password**, with the same server-code validation and
login/refresh endpoints as Parda Manager. Authority levels 3–5 can operate it.
The API address is deployment configuration and never a login field.

## Configure and run

Use Python 3.12+ on Windows. Copy `.env.example` to `.env`, then configure:

```dotenv
PRINTIUM_API_URL=https://pm.basirsoft.com
PRINTIUM_APP_NAME=Printium
PRINTIUM_ICON=assets/printium.svg
PRINTIUM_LANGUAGE=en
PRINTIUM_SERVER_CODE=
PRINTIUM_GALLERY_NAME=
```

Leave the last two values blank for the general client. For a gallery-specific
build, set `PRINTIUM_SERVER_CODE` to the gallery's actual Parda Manager server
code and `PRINTIUM_GALLERY_NAME` to its display name. That build hides server-code
entry and always uses its configured code for login. `en`, `fa`, and `ps` are
supported; the user may choose a language and light/dark mode on the login screen.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\pythonw.exe app.py
```

Development reads `.env` from this repository; `PRINTIUM_*` process variables
override it. Executables use the configuration embedded during the build and
ignore adjacent `.env` files and process-variable overrides. Do not place secrets
in these values: packaging is not encryption. A fixed-gallery executable limits
that client's workflow; the server still enforces the actual account/tenant rights.

## Fast executable builds

First build (or after dependency changes):

```powershell
.\build.ps1 -InstallDependencies
```

Subsequent builds reuse the virtual environment and PyInstaller cache:

```powershell
.\build.ps1
```

The fast default is `dist\Printium\Printium.exe`. Distribute the **whole Printium
folder**, including `_internal`. For a single file, use `.\build.ps1 -OneFile`;
this produces `dist\Printium.exe` and has a slower startup/extraction step.
Use `-EnvFile .env.gallery` to build a particular gallery without editing your
normal `.env`. Keep such files private/ignored; never include account passwords.

The placeholder logo is `assets/printium.svg`. Replace that file, or change
`PRINTIUM_ICON` to another SVG/PNG/ICO. `build.py` automatically produces the
Windows `.ico` and embeds the same icon for the executable and window/taskbar.
No UI code needs changing. `assets/chevron.svg` and `assets/eye.svg` are UI icons.

`build.py --env .env --prepare-only` validates deployment settings and generates
branding without packaging. A packaged `Printium.exe --smoke-test` opens/closes
the real login with no saved session, network request, or print operation. Each
build runs that check automatically before reporting the executable ready.

## Using Printium

Sign in, choose invoice and label printers from **Printers**, then press **Start
printing**. Connecting starts paused. Pause and wait for the current document
before changing printers. The queue shows pending work, submissions, and failures;
preview and explicit retry are available for selected jobs. Activity is collapsible.
Sign out removes the saved credentials after the current operation finishes.

The web app's normal print action sends to Printium. Its chevron retains **Print
offline** for browser printing and exceptional manual settings. The frontend
owns document layout and sends finished PNG pages plus their exact dimensions,
margins, orientation, actual-size scaling, and copies. Printium only selects the
installed printer and applies those settings.

The driver must accept the requested media size. Custom forms may need to be
installed in the driver. Actual-size output can still be clipped by hardware
margins. The old bundled Sumatra executable is retained but no longer used.

**Submitted to printer** means Windows accepted the job; it does not establish
that paper emerged. A local attempt journal prevents reprinting after a lost
acknowledgement. Interrupted submissions require review. Check the physical
printer before explicitly retrying, since another copy may result.

Tokens are kept in Windows Credential Manager through keyring. User preferences,
and the SQLite attempt journal live in `%LOCALAPPDATA%/Printium`.
The process lock prevents two instances from sharing and replaying one journal.
Previews remain local business data. Queue/history is retained by the API for
at most 24 hours from submission, subject to its documented byte/history limits
and Redis persistence configuration. After expiry, open the invoice or tags and
use the normal Print action. No expired job is kept for later resubmission.

## Checks

```powershell
.venv\Scripts\python.exe -m unittest test_ui test_printium -v
```

Tests cover general/fixed-gallery login, hidden infrastructure settings, RTL and
small-window layout, configuration isolation, password visibility, rendering,
native print placement, and recovery. They do not use a live tenant or physical
printer. Actual gallery login and A5/tag output still need acceptance testing.

## Files changed in the Qt polish

| File | Purpose |
| --- | --- |
| `app.py` | Qt startup, shared-journal process lock, application identity, and packaged smoke test. |
| `ui.py` | Compact login/workspace, printer dialog, queue controls, and background-operation feedback. |
| `theme.py` | Consistent light/dark desktop styling. |
| `i18n.py` | English, Dari, and Pashto interface text. |
| `config.py` | Development `.env` and immutable packaged configuration. |
| `.env.example` | Document deployment values and optional fixed gallery. |
| `.env` (ignored) | Local permanent deployment values, created only if absent. |
| `assets/printium.svg` | Easily replaceable placeholder application icon. |
| `assets/chevron.svg` | Dropdown affordance. |
| `assets/eye.svg` | Password visibility action. |
| `build.ps1` | Short first-build/rebuild command with optional single-file output. |
| `build.py` | Validate/embed configuration, generate `.ico`, and run PyInstaller. |
| `requirements.txt` | Add Qt Essentials and dotenv. |
| `requirements-build.txt` | Separate executable-build dependency. |
| `worker.py` | Serialize dispatch and printer-preference changes. |
| `test_ui.py` | Validate login/configuration and responsive Qt behavior. |
| `README.md` | Setup, build, operations, and file review guidance. |
| `.gitignore` | Keep gallery-specific environment files local; existing build/output ignores are preserved. |

The API repository's `docs/printium-integration.md` is also updated to describe
the new login, configuration, and build process. The print protocol is unchanged.

## Preview and binary transfers

Apply API migration 071 and deploy the updated API before installing this client.
Protocol version 2 is checked on the existing queue request; an older API cannot
silently accept incompatible claims. Legacy web tabs/clients remain compatible
with the new API during the coordinated rollout.

Preview fetches a small manifest, then only the requested raw PNG page. Two raw
and two bounded decoded pages are cached. Closing cancels delivery and releases
the UI immediately; sockets already waiting can finish or hit their read timeout
in a background thread. Late responses cannot replace another preview.

Printing claims metadata and downloads one ZIP_STORED manifest/PNG bundle.
No page base64 conversion occurs on the updated path. Per-thread HTTP sessions
keep transfers independent of polling/heartbeats and are closed when work ends.
Unchanged queues use conditional requests, and unchanged tables are not rebuilt.

The scheduler skips incompatible paper and wakes as soon as work finishes.
Local journal records are bounded by time; idle recovery reuses its snapshot.
Native deadlines scale with output pages, bytes, and copies (2 minutes minimum,
30 minutes maximum). Repeated copies reuse small bitmaps in a bounded cache.

Preview windows fit the screen and support maximize/restore, page jumps, fit
page/width, actual pixels, percentage zoom, drag-to-pan, and Ctrl+wheel zoom.
Manual zoom survives resizing. Operational labels support English, Dari, Pashto.
