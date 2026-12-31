# 前任.skill v2.0

**祝愿夏天永不落幕。**<br>
无需 Claude Code，在浏览器里和 ta 聊天<br>
[【下载 v2.0 ZIP】](https://github.com/therealXiaomanChu/ex-skill/archive/refs/heads/v2.0.zip) · [【完整启动指南】](START_HERE.md) · [【原版 Skill 用法】](#原版-skill-用法)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[English](README_EN.md)

## 在电脑上启动

1. **安装 [Python 3.10 或更高版本](https://www.python.org/downloads/)**。已经装好就跳过。Windows 安装时勾选 `Add Python to PATH`。
2. **下载并完整解压**上方的 ZIP。打开解压后包含两个 `Start-Web` 启动文件的文件夹。
3. **按系统启动**。第一次请保持联网，程序会自动安装依赖，可能需要几分钟。

| 系统 | 启动方法 |
| --- | --- |
| macOS | 双击 `Start-Web.command`。若提示没有执行权限，在该文件夹打开终端，运行 `sh Start-Web.command` |
| Windows | 双击 `Start-Web.cmd` |
| Linux | 在该文件夹打开终端，运行 `sh Start-Web.command` |

**聊天时请保持启动窗口打开。** 浏览器没有自动打开时，把窗口里以 `http://127.0.0.1:` 开头的完整地址复制到浏览器。用完后在启动窗口按 `Ctrl+C` 退出。下次直接运行同一个启动文件即可。

## 和 ta 说第一句话

界面首次启动会跟随浏览器语言。点左下角的「设置 → 语言 / Language」，可切换简体中文、繁體中文、English 或日本語。选择保存在本机，不会翻译已有档案或聊天记录。

1. **配置模型。** 点「先配置聊天模型」或联系人列表下方的「设置 → 模型设置」。选好服务商后，可以先用默认的模型和地址。粘贴该服务商的 API Key，点「测试连接」，成功后点「保存」。用本机模型时，先启动 Ollama，选择「Ollama 本机」并填写已安装的模型名，无需密钥。
2. **添加联系人。** 点会话列表右上角的「＋」，在「账号」里输入任意代号，比如 `rain_42`，再点「添加」。这只会创建本机 AI 联系人，不会联系真人。可以直接聊，也可以先点「填写资料」，写下昵称、共同经历或导入聊天片段。
3. **发送消息。** 试着问一句「在干嘛」。首次发送时，在「确认本次对话」里核对要交给模型的内容，再点「确认并发送」。建档后，可在这里或聊天顶部的「人物档案」中点「修改资料」，随时修改关系记忆和人物性格。

已有 Skill 档案会从当前的 `exes/` 目录加载。列表为空或准备换版本时，先看[如何使用原有档案](START_HERE.md#找到原有档案)。

> **隐私与费用**<br>
> 档案和聊天记录保存在本机，默认未加密。使用云端模型时，服务商会收到你确认发送的资料和新消息。每条消息最多附带本次对话中最近的 6 轮问答。重新打开网页后，旧消息只供翻看。测试连接和模型调用可能计费。请只使用有权分享的资料。

---

## 原版 Skill 用法

**只用网页版，读到这里就可以了。** 如果你平时用 Claude Code 或 OpenClaw，可以继续使用原有的 Skill 和档案。

[![Claude Code](https://img.shields.io/badge/Claude%20Code-Skill-blueviolet)](https://claude.ai/code)
[![AgentSkills](https://img.shields.io/badge/AgentSkills-Standard-green)](https://agentskills.io)

> *"你们搞大模型的简直是码神，你们解放了前端兄弟，还要解放后端兄弟，测试兄弟，运维兄弟，解放网安兄弟，解放ic兄弟，最后解放自己解放全人类"*

提供前任的原材料（微信聊天记录、QQ消息、朋友圈截图、照片）加上你的主观描述  
生成一个**真正像ta的 AI Skill**  
用ta的口头禅说话，用ta的方式回复你，记得你们一起去过的地方

⚠️ **本项目仅用于个人回忆与情感疗愈，不用于骚扰、跟踪或侵犯他人隐私。**

[安装到 Claude Code](#安装到-claude-code) · [管理命令](#管理命令) · [效果示例](#效果示例) · [功能特性](#原版-skill-功能特性)

### 安装到 Claude Code

> **重要**：Claude Code 从 **git 仓库根目录** 的 `.claude/skills/` 查找 skill。请在正确的位置执行。

```bash
# 安装到当前项目（在 git 仓库根目录执行）
mkdir -p .claude/skills
git clone --branch v2.0 https://github.com/therealXiaomanChu/ex-skill.git .claude/skills/create-ex

# 或安装到全局（所有项目都能用）
git clone --branch v2.0 https://github.com/therealXiaomanChu/ex-skill.git ~/.claude/skills/create-ex
```

### 依赖（可选）

```bash
# 项目安装
python3 -m pip install -r .claude/skills/create-ex/requirements.txt

# 或者，若已全局安装
python3 -m pip install -r "$HOME/.claude/skills/create-ex/requirements.txt"
```

---
 
### Skill 环境要求
 
- **Claude Code**：免费安装，需要 Node.js 18+（[安装指南](https://docs.anthropic.com/en/docs/claude-code)）
- **API 消耗**：创建一个前任 Skill 大约消耗 5k-15k tokens，取决于聊天记录量
- **付费方式**（二选一）：
  - Claude Pro / Max 订阅：在订阅额度内使用，无需额外配置
  - Anthropic API Key：按量付费，需在 Claude Code 中配置 key
- **替代前端**：也可以使用 [OpenClaw](https://github.com/nicepkg/openclaw) 运行本 Skill
- **不需要 GPU**，不需要本地模型，不需要 Docker
 
---

### 在 Claude Code 中使用

在 Claude Code 中输入：

```
/create-ex
```

按提示输入前任的代号、基本信息、性格画像，然后选择数据来源。所有字段均可跳过，仅凭描述也能生成。

完成后用 `/{slug}` 调用该前任 Skill，开始对话。

### 管理命令

| 命令 | 说明 |
|------|------|
| `/list-exes` | 列出所有前任 Skill |
| `/{slug}` | 调用完整 Skill（像ta一样跟你聊天） |
| `/{slug}-memory` | 回忆模式（帮你回忆那些事） |
| `/{slug}-persona` | 仅人物性格 |
| `/ex-rollback {slug} {version}` | 回滚到历史版本 |
| `/delete-ex {slug}` | 删除 |
| `/let-go {slug}` | 放下 |

---

## 效果示例

> 输入：`初恋，在一起三年，大学时期，ENFP，双子座，话痨，半夜给我发语音，分手后还给我点赞`

**场景一：日常聊天**

```
用户      ❯ 在干嘛

前任.skill ❯ 刚吃完饭 在刷手机
             你呢 怎么突然找我
             [发送了一个表情包]
```

**场景二：回忆杀**

```
用户      ❯ 还记得我们第一次约会吗

前任.skill ❯ 就那个超难吃的意面吗哈哈哈哈
             你还假装很好吃 我都看出来了
             那家店后来倒闭了你知道吗
```

**场景三：深夜emo**

```
用户      ❯ 我有点想你

前任.skill ❯ ...
             嗯
             早点睡吧
```

**场景四：吵架模式**

```
用户      ❯ 你当时为什么不回我消息

前任.skill ❯ 又来了
             我说了我在忙 你非要这样
             算了不想吵
```

---

## 原版 Skill 功能特性

### 数据源

| 来源 | 格式 | 备注 |
|------|------|------|
| 微信聊天记录 | WeChatMsg / 留痕 / PyWxDump 导出 | 推荐，信息最丰富 |
| QQ 聊天记录 | txt / mht 导出 | 适合学生时代的恋情 |
| 朋友圈/微博 | 截图 | 提取公开人设 |
| 照片 | JPEG/PNG（含 EXIF） | 提取时间线和地点 |
| 口述/粘贴 | 纯文本 | 你的主观记忆 |

### 生成的 Skill 结构

每个前任 Skill 由两部分组成，共同驱动输出：

| 部分 | 内容 |
|------|------|
| **Part A — Relationship Memory** | 共同经历、约会地点、inside jokes、争吵模式、甜蜜瞬间、关系时间线 |
| **Part B — Persona** | 5 层性格结构：硬规则 → 身份 → 说话风格 → 情感模式 → 关系行为 |

运行逻辑：`收到消息 → Persona 判断ta会怎么回 → Memory 补充共同记忆 → 用ta的方式输出`

### 支持的标签

**依恋类型**：安全型 · 焦虑型 · 回避型 · 混乱型

**爱的语言**：肯定的言辞 · 精心的时刻 · 接受礼物 · 服务的行动 · 身体的接触

**性格标签**：话痨 · 闷骚 · 嘴硬心软 · 冷暴力 · 粘人 · 独立 · 大男/女子主义 · 浪漫主义 · 实用主义 · 完美主义 · 拖延症 · 工作狂 · 控制欲 · 没有安全感 · 报复性熬夜 · 已读不回 · 秒回选手 · 朋友圈三天可见 · 半夜发语音 …

**星座**：十二星座全支持，影响性格标签的翻译规则

**MBTI**：16 型全支持，影响沟通风格和决策模式

### 进化机制

* **追加记忆** → 找到更多聊天记录/照片 → 自动分析增量 → merge 进对应部分
* **对话纠正** → 说「ta不会这样说」→ 写入 Correction 层，立即生效
* **版本管理** → 每次更新自动存档，支持回滚

---

## Skill 项目结构

本项目遵循 [AgentSkills](https://agentskills.io) 开放标准：

```
create-ex/
├── SKILL.md                # skill 入口（官方 frontmatter）
├── prompts/                # Prompt 模板
│   ├── intake.md           #   对话式信息录入
│   ├── memory_analyzer.md  #   关系记忆提取
│   ├── persona_analyzer.md #   性格行为提取（含标签翻译表）
│   ├── memory_builder.md   #   memory.md 生成模板
│   ├── persona_builder.md  #   persona.md 五层结构模板
│   ├── merger.md           #   增量 merge 逻辑
│   └── correction_handler.md # 对话纠正处理
├── tools/                  # Python 工具
│   ├── wechat_parser.py    # 微信聊天记录解析
│   ├── qq_parser.py        # QQ 聊天记录解析
│   ├── social_parser.py    # 社交媒体内容解析
│   ├── photo_analyzer.py   # 照片元信息分析
│   ├── skill_writer.py     # Skill 文件管理
│   └── version_manager.py  # 版本存档与回滚
├── exes/                   # 生成的前任 Skill（gitignored）
├── docs/PRD.md
├── requirements.txt
└── LICENSE
```

---

## 注意事项

* **聊天记录质量决定还原度**：微信导出 + 口述 > 仅口述
* 建议优先提供：**深夜对话** > **争吵记录** > **日常消息**（最能体现真实性格）
* 本项目不鼓励对前任的不健康执念，如果你发现自己过于沉浸，请寻求专业帮助
* 你的前任是一个真实的人，ta有自己的人生。这个 Skill 只是你记忆中的ta


---

## 社区生态
 
以下项目由社区贡献者独立开发，与本项目互补：
 
| 项目 | 作者 | 说明 |
|------|------|------|
| [ex-cure-skill](https://github.com/W1ndys/ex-cure-skill) | @W1ndys | 关系反思模式，从聊天记录中复盘经验教训 |
| [同事.skill](https://github.com/titanwings/colleague-skill) | @titanwings | 本项目的灵感来源，把同事蒸馏成 AI Skill |
| [simp-skill](https://github.com/BeamusWayne/simp-skill) | @BeamusWayne | 与其怀念前任，不如勇敢追爱 |
 
---


### 写在最后
人的记忆是一种不讲道理的存储介质。
你记不住高数公式，记不住车牌号，记不住今天是几号，但你清楚记得四年前的一个下午ta穿了一件白T恤站在便利店门口等你，手里拿着两根冰棍，一根给你，一根ta自己。
这不公平。
这个 Skill 就是把这些不公平的记忆导出来，从生物硬盘到数字硬盘完成格式转换。
导完以后你或许会发现，ta也没那么好。ta也没那么差。ta就是那样一个人。会在吵完架两小时后问你吃了吗。会在纪念日那天忘了发消息然后第二天假装什么都没发生。
是的，
此刻，阳光在江面碎成一万个夏天，闪烁，又汇聚成一个冬天。这一切在你午睡时发生，你从未察觉。

**Cici** · 项目发起　 **Claude** · Skill 运行　 **Codex** · v1.1.0 修复与回归测试

[版本记录与社区贡献](CHANGELOG.md)

MIT License © [therealXiaomanChu](https://github.com/therealXiaomanChu)
