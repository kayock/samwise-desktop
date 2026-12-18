# Samwise Desktop v0.1

A simple, large-text, high-contrast local desktop assistant for Ubuntu GNOME.

## Features

- Quick answers for:
  - Detected drives and free space
  - Live RAM and GPU health
  - GNOME screen-blanking delay preview
- The preview clearly states that the ordinary delay applies on both AC and battery.
- Changing the ordinary delay requires confirmation in the app. The previous value is saved for Undo, and both the change and restore are read back for verification.
- A separate **Keep screen on while plugged in** toggle, off by default. It uses a temporary GNOME idle-only inhibitor while on AC power. It releases the inhibitor on unplug, when turned off, or when the window closes. It resumes when AC power returns while the toggle is on.
- A local model can choose only named actions with validated inputs: `drives`, `health`, or `blanking`. These actions take no inputs. The model never provides shell commands. Unknown actions and invalid inputs are rejected.
- Local inference only, started on demand when you press **Ask**.
- No network listener, no paid API, no startup entry, and no change to manual locking, suspend, lid-close, or battery settings.

## Requirements

- Ubuntu GNOME desktop session with GTK4 PyGObject (`python3-gi`, `gir1.2-gtk-4.0`) and GNOME Session Manager.
- Python 3.
- For the Ask feature: a local `llama.cpp` runner and a local GGUF model. The tested setup uses Qwen2.5-3B-Instruct Q4_K_M with a CUDA build of `llama.cpp`.
- `lsblk` and `nvidia-smi` provide drive and GPU details when available.

## Install

From this repository:

```bash
chmod +x install.sh uninstall.sh
./install.sh
```

The installer creates:

- `~/.local/share/samwise-desktop/samwise_desktop.py`
- `~/.local/bin/samwise-desktop`
- `~/.local/share/applications/samwise-desktop.desktop`
- `~/Desktop/samwise-desktop.desktop` if `~/Desktop` exists

It does not install packages, services, startup entries, model files, or runtime binaries.

Launch from the GNOME app grid, the desktop icon, or:

```bash
gtk-launch samwise-desktop
```

## Uninstall

```bash
./uninstall.sh
```

This removes the installed app files and launchers. It does not remove your local model or runtime files.

## Model and runtime configuration

Defaults under `~/local-llm`:

- Runner: latest `llama-b*` directory under `~/local-llm/llama.cpp`, with `llama-cli` inside it
- CUDA runtime libraries: latest `cudart-llama-*` directory under `~/local-llm/llama.cpp`
- Model: `~/local-llm/models/qwen2.5-3b-instruct-q4_k_m.gguf`

Environment overrides:

| Variable | Purpose |
| --- | --- |
| `SAMWISE_MODEL_PATH` | Path to the local GGUF model |
| `SAMWISE_LLAMA_ROOT` | Base directory for local runtime and model defaults |
| `SAMWISE_LLAMA_BIN` | Path to the `llama-cli` executable |
| `SAMWISE_LLAMA_DIR` | Directory with `llama.cpp` shared libraries |
| `SAMWISE_CUDART_DIR` | Directory with CUDA runtime libraries |
| `SAMWISE_AC_PATH` | Alternate AC-online file, useful for simulated unplug tests |

No model is bundled in this repository.

## Privacy and safety

- Inference runs locally and only when you press **Ask**.
- The model only selects one of the allowed action names. It cannot supply shell commands or action inputs.
- The model reply is parsed as JSON, checked against the allowlist, and rejected if it contains unknown actions, extra keys, or inputs.
- System details are read with fixed Python code and fixed local commands (`lsblk`, `nvidia-smi`).
- The **Keep screen on while plugged in** toggle uses a GNOME Session Manager inhibitor with the idle-only flag (8). It does not change the global blanking delay, manual locking, suspend, lid-close, or battery settings.
- Changing the ordinary blanking delay happens only after confirmation in the app and applies on both AC and battery. Undo restores the saved previous value.

## Tests

Run the reproducible tests from the repository root:

```bash
python3 -m unittest discover -s tests -v
```

The tests use a temporary in-memory GSettings backend and temporary directories. They do not change your real blanking delay, start the real model, or require network access. They cover:

- Action parsing, allowlist validation, and rejected actions
- Missing-model handling
- JSON extraction and text formatting
- AC state reading and drive/health output headings
- Blanking delay change and restore with the temporary settings backend
- Portable install and uninstall in a temporary HOME
- A scan for hardcoded home paths and common private-data markers

## License

Samwise Desktop is released under the MIT License. Copyright 2026 Eric Z Fox. See [LICENSE](LICENSE).
