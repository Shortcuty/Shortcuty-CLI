# Changelog

## 1.3.2 (2026-12-03)

- Add a working CLI project manifest example and distinguish it from Studio workspace exports.

## 1.3.1 (2026-12-03)

- Expand the offline language guide and add compile-tested examples for text, dates, optional JSON fields, bounded control flow, and native file saving.

## 1.3.0 (2026-12-03)

- Check and compile Shortcuty Script with an account API key. The compiler runs on Shortcuty and saves an unsigned workflow locally.
- Read the language guide and copy bundled examples offline with `shortcuty docs`.

## 1.1.0 — 2026-10-15

- Sign local unsigned workflows with `shortcuty sign FILE`. Uploads and downloads
  stream without an API key; server filenames are sanitized, output is checked,
  and existing files stay protected unless `--force` is supplied.
- Set visibility, turn iOS 26 AI requirements off, clear optional fields, and send
  create/update requests as JSON or URL-encoded Form.
- Add request timeouts and clearer, redacted errors. Writes are never retried
  automatically; submission output shows scan and review state.
- Fix nullable descriptions, GIF screenshots, history and screenshot field names,
  update checks, and building wheels from source archives.
- Keep JSON output clean and retain existing commands, default JSON encoding,
  API-key configuration, and Python 3.8+ support.
