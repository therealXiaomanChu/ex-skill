# ex.skill v2.0

**May summer never end.**<br>
Chat with them in your browser. No Claude Code required.<br>
[【Download v2.0 ZIP】](https://github.com/therealXiaomanChu/ex-skill/archive/refs/heads/v2.0.zip) · [【Full startup guide】](#startup-guide) · [【Original Skill setup】](#original-skill)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[中文](README.md)

## Startup guide

1. **Install [Python 3.10 or later](https://www.python.org/downloads/)** if needed. On Windows, select `Add Python to PATH` if prompted.
2. **Download the ZIP above and extract it completely.** Open the folder containing the two `Start-Web` files.
3. **Start the app** using the instructions for your operating system. The first launch needs internet access to install dependencies and may take a few minutes.

| System | How to start |
| --- | --- |
| macOS | Double-click `Start-Web.command`. If the file lacks execute permission, open Terminal in that folder and run `sh Start-Web.command`. |
| Windows | Double-click `Start-Web.cmd`. |
| Linux | Open a terminal in the extracted folder and run `sh Start-Web.command`. |

**Keep the terminal window open while you chat.** If the browser doesn't open, copy the full address starting with `http://127.0.0.1:` from the terminal into your browser. Press `Ctrl+C` in the terminal to stop the app. Run the same launcher next time.

### Send your first message

The interface follows your browser language on first launch. Go to **Settings → Language** to choose 简体中文, 繁體中文, English or 日本語. Your choice is saved locally. Existing profiles and messages keep their original text.

1. **Connect a model.** Click **Set up a chat model** on the welcome screen or **Settings → Model settings** at the bottom of the sidebar. Choose a provider, keep the suggested model and address, and paste that provider's API key. Click **Test connection** to test, then **Save** to save. For a local model, start Ollama, choose **Ollama (local)** and enter the name of a model you've installed. No key is required for Ollama.
2. **Add a contact.** Click **＋** above the conversation list, type any alias such as `rain_42` in **Account ID**, then click **Add**. This creates a local AI contact. It never messages a real person. Start chatting right away or choose **Fill in profile** to add a nickname, shared memories or chat excerpts.
3. **Say hello.** Send a short message. When **Review before sending** appears, review what the model will receive and click **Confirm and send** to send it. Once you have a profile, you can use **Edit profile** here or in the chat header’s **Profile** dialog to revise memories and personality.

> **Privacy and costs**<br>
> Profiles and chat history are stored locally without encryption. A cloud provider receives the material you approve, new messages and up to six recent exchanges from the current session. Reopening the page displays saved messages without automatically sending them to the model. Connection tests and model requests may incur charges. Only share material you have permission to use.

### Existing profiles and upgrades

The standalone app looks for profiles in `exes/` next to the launchers. To upgrade, stop the app and back up the entire folder, including hidden files. Extract the new version into a separate directory. Copy `exes/` there before the first launch or point the launcher to your existing folder. Run one of these commands from the new directory, replacing the example path with your own.

**Windows PowerShell**

```powershell
.\Start-Web.cmd --base-dir "D:\My Project\exes"
```

**macOS or Linux**

```sh
sh Start-Web.command --base-dir "$HOME/My Project/exes"
```

### Troubleshooting

- **Installation stopped?** Check that you can write to the extracted folder and that the computer is online. On Linux, install your distribution's Python `venv` package if prompted. Run the launcher again.
- **Model connection failed?** Verify the provider, model ID and API key. Use a trusted API base URL. A key management page cannot receive chat requests.
- **Asked for the key again?** By default, the key lasts only for the current page. Select **用系统凭据库记住 API Key** to save it in the system credential store if available.

---

## Original Skill

**You can skip this section if you only use the browser app.** Existing Claude Code and OpenClaw users can continue using their Skills and profiles.

[![Claude Code](https://img.shields.io/badge/Claude%20Code-Skill-blueviolet)](https://claude.ai/code)
[![AgentSkills](https://img.shields.io/badge/AgentSkills-Standard-green)](https://agentskills.io)

> *"Every goodbye deserves a gentle place to rest."*

Provide source materials from your past relationship (chat logs, photos, social media posts) plus your own descriptions.
Generate an **AI Skill that truly sounds like them** —
speaks with their catchphrases, replies in their style, remembers the places you went together.

⚠️ **This project is for personal reflection and emotional healing only. Not for harassment, stalking, or privacy invasion.**

[Install in Claude Code](#install-in-claude-code) · [Commands](#commands) · [Examples](#examples) · [Features](#original-skill-features)

### Install in Claude Code

```bash
# Install to current project
mkdir -p .claude/skills
git clone --branch v2.0 https://github.com/therealXiaomanChu/ex-skill.git .claude/skills/create-ex

# Or install globally
git clone --branch v2.0 https://github.com/therealXiaomanChu/ex-skill.git ~/.claude/skills/create-ex
```

### Dependencies (optional)

```bash
# Project installation
python3 -m pip install -r .claude/skills/create-ex/requirements.txt

# Or, for a global installation
python3 -m pip install -r "$HOME/.claude/skills/create-ex/requirements.txt"
```

---

### Use the Skill

In Claude Code, type:

```
/create-ex
```

Follow the prompts: enter a codename, basic info, personality traits, then choose data sources. All fields except the codename can be skipped.

After creation, use `/{slug}` to chat with the generated ex Skill.

### Commands

| Command | Description |
|---------|-------------|
| `/list-exes` | List all ex Skills |
| `/{slug}` | Full Skill (chat like them) |
| `/{slug}-memory` | Memory mode (recall shared experiences) |
| `/{slug}-persona` | Persona only |
| `/ex-rollback {slug} {version}` | Rollback to a previous version |
| `/delete-ex {slug}` | Delete |
| `/let-go {slug}` | Gentle alias for delete |

---

## Examples

> Input: `First love, 3 years together in college, ENFP, Gemini, talkative, sends voice messages at 2am, still likes my posts after breakup`

**Scenario 1: Casual Chat**

```
You          ❯ whatcha doing

Ex.skill     ❯ just had dinner, scrolling my phone
               why'd you message me out of nowhere
               [sends a meme]
```

**Scenario 2: Memory Lane**

```
You          ❯ remember our first date?

Ex.skill     ❯ the one with the terrible pasta? lmao
               you pretended it was good, I totally noticed
               that restaurant closed down btw, did you know?
```

**Scenario 3: Late Night Emo**

```
You          ❯ I kinda miss you

Ex.skill     ❯ ...
               yeah
               get some sleep
```

---

## Original Skill features

### Data Sources

| Source | Format | Notes |
|--------|--------|-------|
| WeChat | txt / html / json / csv exports | Recommended, richest data |
| QQ | txt / mht export | Great for school-era relationships |
| Social Media | Screenshots | Extracts public persona |
| Photos | JPEG/PNG with EXIF | Timeline and location extraction |
| Narration | Plain text | Your subjective memories |

### Generated Skill Structure

Each ex Skill has two parts working together:

| Part | Content |
|------|---------|
| **Part A — Relationship Memory** | Shared experiences, date spots, inside jokes, fight patterns, sweet moments, timeline |
| **Part B — Persona** | 5-layer structure: Hard rules → Identity → Speech style → Emotional patterns → Relationship behavior |

### Supported Tags

**Attachment Styles**: Secure · Anxious · Avoidant · Disorganized

**Love Languages**: Words of Affirmation · Quality Time · Receiving Gifts · Acts of Service · Physical Touch

**Personality Tags**: Talkative · Reserved · Tough-love · Silent treatment · Clingy · Independent · Romantic · Pragmatic · Perfectionist · Procrastinator · Workaholic · Jealous · Insecure · Night owl · Leaves on read · Instant replier ...

### Evolution

* **Append memories** → New chat logs or photos → Auto-analyze and merge
* **Conversation corrections** → "They wouldn't say that" → Instant correction
* **Version management** → Auto-archive on every update → Rollback supported

---

## Philosophy

> Every relationship teaches us something.
> Some people leave, but their words, their laughter, the way they got angry —
> all of it stays in your neural network.
> This Skill just helps you migrate those memories from biological to digital neural networks.
> Not to hold on, but to say a proper goodbye.

---

## Acknowledgments

The architecture of this project is directly inspired by **[colleague-skill (同事.skill)](https://github.com/titanwings/colleague-skill)** by [titanwings](https://github.com/titanwings). colleague-skill pioneered the idea of "distilling a person into an AI Skill" with its dual-layer architecture (Work Skill + Persona). Ex-Partner.skill adapts this framework from workplace to romantic relationships. Huge respect to the original author's creativity and open-source spirit.

This project follows the [AgentSkills](https://agentskills.io) open standard, compatible with Claude Code and OpenClaw.

---

**Cici** · project creator　 **Claude** · skill runtime　 **Codex** · v1.1.0 fixes and regression tests

[Release notes and community credits](CHANGELOG.md)

MIT License © [therealXiaomanChu](https://github.com/therealXiaomanChu)
