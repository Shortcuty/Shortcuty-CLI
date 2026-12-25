# Shortcuty Creator CLI

A command-line interface for managing shortcuts via the Shortcuty Creator API v1.

[Creator API documentation](https://github.com/Shortcuty/ShortcutyDocs)

## Features

- Create, update, and manage shortcuts
- Upload and delete screenshots
- View shortcut history and changelogs
- List and filter your shortcuts
- JSON output support for scripting
- Sign local unsigned `.shortcut` files

## Prerequisites

- Python 3.8 or higher
- pip (Python package manager)

## Installation

```sh
python -m pip install --upgrade https://github.com/Shortcuty/Shortcuty-CLI/releases/download/v1.2.0/shortcuty_cli-1.2.0-py3-none-any.whl
```

If you already installed 1.2.0 before the 100,000-action update, or want to switch from 1.3.x, reinstall the wheel:

```sh
python -m pip install --force-reinstall --no-deps https://github.com/Shortcuty/Shortcuty-CLI/releases/download/v1.2.0/shortcuty_cli-1.2.0-py3-none-any.whl
```

### Verify Installation

```bash
shortcuty --help
```

If the command is not found, add the Python scripts directory to your PATH.

## Compile Shortcuty Script

With an API key configured, run:

~~~sh
shortcuty docs
shortcuty docs --example greeting > greeting.shortcuty
shortcuty check greeting.shortcuty
shortcuty compile greeting.shortcuty -o greeting.shortcut
~~~

Docs and examples work offline. Check and compile send the entry file and its local imports (or files embedded in a project manifest) to Shortcuty over HTTPS. Compiling saves an unsigned workflow; use `shortcuty sign` to sign it.

### Large projects

Projects exceeding normal limits move to the background queue automatically. The CLI prints a job ID for result retrieval or cancellation:

```sh
shortcuty compiler-job JOB_ID -o Main.shortcut
shortcuty compiler-job JOB_ID --cancel
```

The queue has no per-job time limit and accepts one active job per account, with up to 100,000 actions subject to memory, source-size, expansion, and output-size limits. Completed results are available for up to 15 minutes.

## Configuration

Create an API key in Account Settings → API Key Management on [browse.shortcuty.app](https://browse.shortcuty.app).

Set `SHORTCUTY_API_KEY` in your environment. The `--api-key` flag overrides it, but command-line keys may appear in shell history or process listings. For compiler commands only, you can use `SHORTCUTY_COMPILER_TOKEN`. The CLI does not save API keys in a config file.

Categories and signing require no API key.

## Usage

### List Categories (Public)

```bash
shortcuty categories
```

### Create a Shortcut

Create a draft shortcut:

```bash
shortcuty create --sharing-url "https://www.icloud.com/shortcuts/abc123" \
  --description "My awesome shortcut" \
  --category "Productivity"
```

Create with additional options and immediately submit for review:

```bash
shortcuty create --sharing-url "https://www.icloud.com/shortcuts/abc123" \
  --description "My awesome shortcut" \
  --category "Productivity" \
  --requires-ios26-ai \
  --updater-type shortcuty \
  --auto-submit
```

Use `--visibility private` to create a private shortcut. The default is public.

### List Your Shortcuts

```bash
shortcuty list --page 1 --per-page 20
```

Page numbers and page sizes must be positive.

### Get Shortcut Details

```bash
shortcuty get <uuid>
```

### Get Shortcut History

```bash
shortcuty history <uuid>
```

### Submit Shortcut for Review

```bash
shortcuty submit <uuid>
```

### Update Shortcut

Update one or more fields:

```bash
shortcuty update <uuid> \
  --description "Updated description" \
  --sharing-url "https://www.icloud.com/shortcuts/new-url" \
  --category "Productivity" \
  --version "2.0" \
  --changelog "What's new in this version"
```

Set a boolean to false or clear an optional field explicitly:

```bash
shortcuty update <uuid> --no-requires-ios26-ai --visibility private
shortcuty update <uuid> --clear-description --clear-category
```

`--clear-description` and `--clear-category` send JSON `null`; they require the
default JSON body format. An empty string can also be sent with `--description ""`.
Use either a field value or its clear option in one command.

A new update replaces the entire pending proposal. Include all unapproved changes
and release notes you want to keep. Successful submission or an update accepted
for review does not mean approval: inspect the message, `status`, and `scan_queued`,
then use `get` or `history` to check progress.

### Upload Screenshot

```bash
shortcuty upload-screenshot <uuid> /path/to/screenshot.png
```

PNG, JPEG, and GIF files are supported. The API allows at most five screenshots.

### Delete Screenshot

```bash
shortcuty delete-screenshot <uuid> <screenshot_id>
```

### Sign a Local Shortcut

```bash
shortcuty sign "My Shortcut.shortcut"
shortcuty sign "My Shortcut.shortcut" --output "Signed/My Shortcut.shortcut"
shortcuty sign "My Shortcut.shortcut" --output "result.shortcut" --force
shortcuty --json sign "My Shortcut.shortcut" --timeout 900
shortcuty sign "My Shortcut.shortcut" --compatibility
```

Sign an unsigned `.shortcut` file with the [Shortcuty signing service](https://sign.shortcuty.app).
By default, the signed file is saved in the current directory using the server's suggested filename.

| Option | Purpose |
|---|---|
| `--output PATH`, `-o PATH` | Choose an output path; its parent directory must exist. |
| `--compatibility` | Explicitly request a lower declared minimum client version. The current CLI limits this option to 1 MiB of unsigned input. |
| `--force` | Allow overwriting the output file. |
| `--timeout SECONDS` | Signing read timeout; default: **300 seconds**. |

Without `--compatibility`, the CLI uses the signing service's default behavior; it does not explicitly disable compatibility processing. Compatibility processing does not convert actions or guarantee runtime compatibility. The input is uploaded unchanged, warnings go to stderr, and the CLI does not automatically retry signing in another mode.

The CLI streams transfers and verifies the signed file's format, length, and supplied checksums before saving it atomically.

**Overwrite warning:** `--force` can replace an existing file, including the input.

See the [Signing API documentation](https://github.com/Shortcuty/Signing-Server-API-Documentation)
for API details.

### Check for Updates

```bash
shortcuty check-updates
```

### Update CLI

Install the latest CLI from GitHub `main`:

```bash
shortcuty cli-update
```

The updater won’t move from 1.3.x to 1.2.0. To switch, [install the 1.2.0 wheel directly](#installation).

## Global Options

Global options appear before the command name. `shortcuty --version` displays
the installed CLI version; `shortcuty update --version` sets a shortcut version.

### Request Body Format

Create and update default to JSON. URL-encoded Form uses the same field names:

```bash
shortcuty --body-format form update <uuid> --version "1.2.0" --changelog "Bug fixes"
```

### Timeouts and Errors

```bash
shortcuty --timeout 120 list --page 2 --per-page 20
```

Creator API commands use a **60-second** read timeout. Set `--timeout` before
the command to change it. Signing has its own [timeout option](#sign-a-local-shortcut).

Errors go to stderr and return a nonzero exit code. After a timeout or server
error, check the result before trying a write again: use `list` after creation,
`get <uuid>` after submission, and `history <uuid>` after an update.

### Skip Update Check

Disable automatic update checks for a command:

```bash
shortcuty --no-check-updates list
```

Automatic checks run after successful human-readable Creator commands. Help,
version, JSON output, and signing skip them. Notifications go to stderr.

### JSON Output

Use `--json` for machine-readable output:

```bash
shortcuty --json list
shortcuty --json get <uuid>
shortcuty --json categories
```

## Development and Tests

```bash
python -m pip install -e .
python -m unittest discover -v
```

Tests use synthetic workflows, fake HTTP responses, and a network guard. They do
not need an account, real API key, Apple signer, or service mutations. CI covers
Python 3.8 and 3.12, including Windows and macOS.
