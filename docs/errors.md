# Merope error codes (MER-E####)

One table so logs are searchable and a crash line on the phone says what broke. The source of truth is
`merope/errors.py` (`errors.CODES`); a test checks that every code there is listed here. Look a code up with
`grep MER-E0103 data/merope.log`.

Areas: 01 updates, 02 speech-to-text, 03 text-to-speech, 04 jobs (sisters), 05 drive (screen control), 09 crashes.

| Code | Name | Area | Retryable | What happened |
|---|---|---|---|---|
| MER-E0101 | `update_feed_unreachable` | updates | yes | The update feed could not be read (offline, timeout or an HTTP error). |
| MER-E0102 | `update_feed_malformed` | updates | no | The update feed was read but a field is missing or has the wrong type. |
| MER-E0103 | `update_download_damaged` | updates | yes | The update download's sha256 did not match the feed; nothing was unpacked. |
| MER-E0104 | `update_apply_failed` | updates | yes | Unpacking or writing the new files failed part-way (the old version is in versions/). |
| MER-E0105 | `update_packages_failed` | updates | yes | Installing new Python packages after an update failed. |
| MER-E0106 | `update_rolled_back` | updates | no | A new build crashed or quit twice in its first 2 minutes; Merope went back by herself. |
| MER-E0107 | `update_not_running` | updates | yes | After the update restart, the build running is not the one that was installed. |
| MER-E0108 | `update_withdrawn` | updates | no | The build this copy runs was withdrawn in the feed; the newest good build is offered. |
| MER-E0109 | `update_required` | updates | no | This copy is below the feed's min_version or older than max_age_days: the update is forced. |
| MER-E0201 | `stt_backend_failed` | speech-to-text | yes | A speech-to-text model or device failed to load; the next one is tried. |
| MER-E0202 | `stt_unavailable` | speech-to-text | no | No speech-to-text backend worked at all; she can't hear until it is fixed. |
| MER-E0301 | `tts_eleven_failed` | text-to-speech | yes | ElevenLabs could not say a line (no key, quota, offline); the free voice says it. |
| MER-E0302 | `tts_edge_failed` | text-to-speech | yes | The online Edge voice could not say a line; the offline voice says it. |
| MER-E0303 | `tts_silent` | text-to-speech | yes | Every voice engine failed for a line: it was shown but not spoken. |
| MER-E0401 | `job_start_failed` | jobs | yes | A sister's job could not start (the helper program did not run). |
| MER-E0402 | `job_failed` | jobs | yes | A sister's job stopped with an error, went idle too long or hit its limit. |
| MER-E0501 | `drive_action_failed` | drive | yes | A click, key or typing step raised an error. |
| MER-E0502 | `drive_check_failed` | drive | yes | A step ran but its check (screen diff / fact check) failed; it is retried. |
| MER-E0901 | `native_crash` | crash | no | A hard crash in native code (access violation, segmentation fault, stack overflow...). |
| MER-E0902 | `python_fatal` | crash | no | A fatal Python error ended the process. |

## Where they are logged
- Updates: `merope/updater.py` (feed, download, apply, packages, withdrawn/forced) and `merope/update_guard.py`
  (rolled back, not running after restart).
- Speech-to-text: `merope/stt.py`. Text-to-speech: `merope/tts.py`. Jobs: `merope/jobs.py`. Drive: `merope/drive.py`.
- Crashes: `merope/crash_report.py` reads `data/crash.log` at the next start and sends one line to Telegram
  (version, channel, code, crash kind, top frame inside the merope package; never personal data or other paths).

## Adding a code
Add the row to `errors.CODES` and to this table (same order), then log it with `errors.log(code, detail)`.
