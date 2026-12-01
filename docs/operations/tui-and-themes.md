# Interactive TUI, Console Shortcuts, and Themes

English · [简体中文](../zh-CN/operations/tui-and-themes.md) · [Documentation](../README.md)

Ergora provides an inline terminal interface (`ergora tui`), customizable keyboard shortcuts (`ergora keymap`), monochrome themes and character animations (`ergora theme` and `ergora pet`), and an Obsidian Dark web console (`ergora serve` or `ergora console`). All UI assets stay local and offline.

## 1. Install Optional TUI Extras

The core CLI runs with only `PyYAML` and `jsonschema`. For rich line editing, keyboard completion, and local GIF animation conversion, install the optional `tui` extra:

```bash
pip install '.[tui]'
```

Check optional package readiness at any time:

```bash
ergora doctor --json
```

If `prompt_toolkit` is absent, `ergora tui` falls back to standard line input without errors.

## 2. Start and Use the Inline TUI

![Ergora inline TUI session](../assets/demos/tui-inline-session.svg)

Start an interactive session in the terminal:

```bash
ergora tui
```

You can also bind a project, pick a mode, pass a startup prompt, or resume a previous session:

```bash
ergora tui --project demo-opt --mode guided
ergora tui -p "/status"
ergora tui -c
ergora tui -r SESSION_ID
```

Common startup flags:

| Flag | Purpose |
|---|---|
| `--project PROJECT` | Bind the session to one registered project |
| `-p, --prompt PROMPT` | Run one initial prompt or slash command on startup |
| `-c, --continue` | Continue the latest recorded session for the project |
| `-r, --resume SESSION` | Attach to one recorded session ID |
| `--mode {plan,guided,goal_lock}` | Set the initial execution mode |
| `--model MODEL` | Set the preferred model label for this session |
| `--goal GOAL` | Draft a local Goal Lock contract on startup (`--yes` approves immediately) |
| `--animation-mode {default,fun,minimal,off}` | Select startup animation frequency |
| `--banner` | Print one ANSI-free banner for non-interactive CI output |
| `--allow-shell` | Allow `!command` local execution without shell expansion |

### Input Prefixes

The TUI composer supports five fast prefixes:

| Prefix | Action | Example |
|---|---|---|
| `/` | Run a slash command | `/status`, `/plan`, `/keymap` |
| `@` | Pin a workspace file or path reference into session context | `@train.py` |
| `#` | Pin a persistent session constraint preserved across `/compact` | `#keep baseline unchanged` |
| `!` | Run a local command directly when you pass `--allow-shell` (`stdin` closed, output bounded) | `!git status -sb` |
| `?` | Show the keyboard shortcut cheat sheet | `?` |

### Core Slash Commands

| Command | Purpose |
|---|---|
| `/status`, `/doctor`, `/config` | Show project state, optional extras, theme, and active settings |
| `/plan`, `/permissions`, `/backend`, `/model` | Switch to readonly Plan mode, check boundaries, preview or apply role backends and models (`preview_sha256`), or inspect bindings and set session model |
| `/goal`, `/approve`, `/stop` | Draft, approve, or stop a local session Goal Lock |
| `/dag`, `/agents`, `/review`, `/evidence`, `/diff` | Inspect tasks, agent runs, review queue, evidence, and working-tree diff |
| `/context`, `/compact`, `/rewind`, `/clear` | Inspect pinned context, compact history, rewind checkpoints, or clear transcript |
| `/theme`, `/pet`, `/keymap`, `/console`, `/help`, `/exit` | Manage themes, local pet packs, shortcuts, web console URL, help, and exit |

### Local Goal Lock Boundary

In this release, `/goal` and `--goal` create a **local session** Goal Lock contract in the TUI. A local Goal Lock pins your objective and `#` constraints inside the current terminal session. It does not start background workers, override readonly grants, or authorize real GPU training. [Active Plan](../PLAN.md) tracks backend Supervisor enforcement separately.

## 3. Customize Keyboard Shortcuts

Ergora ships 15 default keyboard bindings aligned with modern terminal and editor workflows. Ergora stores shortcuts in `$ERGORA_HOME/keybindings.json`.

Inspect active bindings:

```bash
ergora keymap
ergora keymap --json
```

Override one binding or reset defaults:

```bash
ergora keymap --set command.palette=Ctrl+Shift+P
ergora keymap --reset
```

Key default shortcuts across TUI and Web Console:

| Action | Default Keys | Scope |
|---|---|---|
| Cycle execution mode (`Plan -> Guided -> Goal Lock`) | `Shift+Tab` | Global |
| Queue a follow-up prompt while running | `Tab` | Composer |
| Open fuzzy command palette | `Ctrl+P` / `Ctrl+K` | Global |
| Interrupt active turn or close overlay | `Esc` | Global |
| Open checkpoint rewind menu | `Esc Esc` | Global |
| Expand full transcript or clear viewport | `Ctrl+O` / `Ctrl+L` | Global |
| Reverse-search history or open `$EDITOR` | `Ctrl+R` / `Ctrl+G` | Composer |
| Switch workspace views (Tasks, Agents, Review, Evidence) | `Ctrl+1` .. `Ctrl+4` | Workspace |
| Open shortcut cheat sheet | `?` | Composer |

If `$ERGORA_HOME/keybindings.json` becomes corrupt, Ergora reports an explicit parse error instead of silently hiding it. Run `ergora keymap --reset` to restore clean defaults.

## 4. Obsidian Dark Theme and Character Animations

Ergora uses a restrained **Obsidian Dark** monochrome palette (`#0D0F12` canvas, `#13161B` surface, `#F8FAFC` pure white highlights) paired with the monochrome **Convergent Prism** mark.

Inspect theme tokens and built-in animations:

```bash
ergora theme show
ergora theme animations
ergora theme banner --scene startup --mode default
```

The 26 built-in animations span six scenes and follow a dual-tier selection policy:

- **90% default geometry tier**: 15 subtle monochrome geometric prism animations across all scenes (6 for `startup`, `<= 450 ms` startup budget).
- **10% fun easter-egg tier**: 11 original pure-text animations across all scenes (4 for `startup`). Set `--animation-mode minimal` for geometry only, `--animation-mode fun` for higher easter-egg frequency, or `--animation-mode off` to disable.

### Local-Only Custom GIF and Pet Importer

You can import local GIF animations or `awesome-codex-pet` directories (`pet.json` plus spritesheet) into `$ERGORA_HOME/animations/` without adding binary media to the Ergora repository.

Browse the curated 23-pet catalog (`awesome-codex-pet` slugs):

```bash
ergora pet catalog
```

Install one pet locally from a curated slug or local `pet.json` directory, or import a local GIF:

```bash
ergora pet install codex-orb--legeling
ergora pet install /path/to/pet-dir --from-dir --slug my-pet
ergora theme import-gif /path/to/loop.gif --id custom-loop --scene idle
ergora pet list
ergora pet preview --id pet-codex-orb--legeling-startup
```

Security and license boundaries for custom animations:

1. **Apache-2.0 hygiene**: Imported packs stay strictly inside your local `$ERGORA_HOME`. Never commit third-party `CC BY-NC` artwork or raster media into the Ergora repository.
2. **Download and image guards**: Remote slug installs allow only `raw.githubusercontent.com` over HTTPS without redirects and enforce public DNS IP checks. Image loading caps each frame at `4,000,000` pixels and `4096 px` per edge.
3. **Terminal safety**: Custom animations strip unsafe OSC, C0, and C1 control sequences and allow only safe SGR color codes.

## 5. Obsidian Web Console Controls

Start the local web console (requires the `web` extra, installed by default via `scripts/install.sh`):

```bash
ergora serve
```

You can also use the alias `ergora console --port 8977`. The console listens only on loopback (`127.0.0.1`), loads zero external CDNs, and defaults to Obsidian Dark.

Web console controls:

- Press `Ctrl+K` / `Cmd+K` to open the command palette.
- Press `Alt+G` to open the Goal Mode drawer, `Alt+T` to toggle Obsidian Dark and Light theme, and `Alt+R` to refresh workspace state.
- Use the top-right status button to inspect read-only Goal Mode status, and use the bottom-left sidebar character widget to cycle or pause monochrome animations.

Read [Use the local console](console.md) and [Diagnose and manage services](services.md) for loopback authentication and service lifecycle rules.
