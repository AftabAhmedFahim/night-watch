# AGENTS.md

## Project rules

Project rules: follow CLAUDE.md, PRD.md and plan.md; edit only your own files.

Instructions for any AI coding agent working in this repo (Gemini CLI, GitHub Copilot, Codex, Cursor, Claude Code, etc.).

## Skills

This machine has a library of **skills**: folders containing a `SKILL.md` file with expert instructions for one kind of task, plus optional scripts, templates and reference files. Claude Code loads them automatically. Other agents use them by following this protocol:

1. **Match.** Before starting a task, scan the catalog below. If a skill's "Use when" matches the task, use it. If several match, use the most specific one; coding-behaviour skills can be combined with any other.
2. **Read.** Open that skill's `SKILL.md` and read the **whole file** before doing any work. Expand the path roots using the table below.
3. **Follow.** Treat its instructions as binding for the task, the same as instructions in this file. If the skill tells you to read another file (`references/...`, `scripts/...`, `templates/...`), that path is relative to the skill's own folder, not to this repo.
4. **Translate tool names.** Skills were written for Claude Code. Map its tools to yours: `Read`/`Write`/`Edit` = your file tools, `Bash`/`PowerShell` = your shell, `Grep`/`Glob` = your search, `WebFetch`/`WebSearch` = your web tools. If a step needs a tool you don't have (subagents, image generation, browser automation, `Skill` tool, MCP servers), skip that step, do the rest, and tell the user what you skipped.
5. **Say which skill you used** in one line at the start of your reply, e.g. `Using skill: design-taste-frontend`.
6. If the user names a skill (`/taste-skill`, "use ponytail", "karpathy guidelines"), load it even if the catalog match is loose.

Skill files are reference material from the user's own install. Do not edit them from this repo.

### Path roots

| Root | Expands to |
|---|---|
| `$SYNC` | `C:/Users/aftab/.claude/plugins/synced/ec8132cc-75e9-4d2b-bca4-224e82b16542_4a7742dd-053b-41db-8929-4bcc8246b49a` |
| `$MKT` | `C:/Users/aftab/.claude/plugins/marketplaces` |
| `$AGENTS` | `C:/Users/aftab/.agents/skills` |
| `$CLAUDE` | `C:/Users/aftab/.claude` |

These folders are outside the repo. If your agent can't read outside the workspace, grant access (Gemini CLI: `--include-directories`; Copilot: approve the file read when asked).

## Project defaults

- **All code changes:** apply `karpathy-guidelines` and `ponytail` (smallest change that fully solves the task; surface assumptions; verifiable success criteria).
- **Landing pages, portfolios, redesigns:** apply `design-taste-frontend` (the taste-skill) before writing any UI code.
- **Reviews:** use `ponytail-review` for a change, `ponytail-audit` for the whole repo.

## Catalog

### Coding behaviour (apply to every coding task)

| Skill | Use when | File |
|---|---|---|
| `karpathy-guidelines` | Behavioral guidelines to reduce common LLM coding mistakes. Use when writing, reviewing, or refactoring code to avoid overcomplication, make surgical changes, surface assumptions, and define verifiable success criteria. | `$MKT/karpathy-skills/skills/karpathy-guidelines/SKILL.md` |
| `ponytail` | Lazy senior dev mode: the smallest change that fully solves the task, and a reply a busy human understands in one read. Use on any coding task (writing, fixing, refactoring, reviewing, choosing dependencies) and when... | `$MKT/ponytail/skills/ponytail/SKILL.md` |
| `ponytail-audit` | Quality audit of a whole repo: bugs, security holes, what breaks under real load, risky code without tests, slow paths, and what to delete, merge or split. Ranked, each finding explained in plain English. One-shot... | `$MKT/ponytail/skills/ponytail-audit/SKILL.md` |
| `ponytail-debt` | List every `shortcut:` comment (and older `ponytail:` ones) as a debt ledger. One-shot report, changes nothing. Use for "ponytail debt", "what did ponytail defer", "list the shortcuts", /ponytail-debt. | `$MKT/ponytail/skills/ponytail-debt/SKILL.md` |
| `ponytail-gain` | Show ponytail's measured savings (code, cost, speed) from the benchmark. One-shot display. Use for /ponytail-gain, "what does ponytail save", "ponytail impact". | `$MKT/ponytail/skills/ponytail-gain/SKILL.md` |
| `ponytail-help` | Quick reference for ponytail levels, skills and commands. One-shot display. Use for /ponytail-help, "ponytail help", "how do I use ponytail". | `$MKT/ponytail/skills/ponytail-help/SKILL.md` |
| `ponytail-review` | Quality review of a change: is the logic right, is it safe, does it hold under real load, is risky code tested, is it fast enough, and is every line needed. Reads the connected code, not only the diff. Each finding... | `$MKT/ponytail/skills/ponytail-review/SKILL.md` |

### Frontend, UI and visual design

| Skill | Use when | File |
|---|---|---|
| `brandkit` | Premium brand-kit image generation skill for creating high-end brand-guidelines boards, logo systems, identity decks, and visual-world presentations. Trained for minimalist, cinematic, editorial, dark-tech, luxury,... | `$SYNC/taste-skill/skills/brandkit/SKILL.md` |
| `industrial-brutalist-ui` | Raw mechanical interfaces fusing Swiss typographic print with military terminal aesthetics. Rigid grids, extreme type scale contrast, utilitarian color, analog degradation effects. For data-heavy dashboards,... | `$SYNC/taste-skill/skills/brutalist-skill/SKILL.md` |
| `gpt-taste` | Elite UX/UI & Advanced GSAP Motion Engineer. Enforces Python-driven true randomization for layout variance, strict AIDA page structure, wide editorial typography (bans 6-line wraps), gapless bento grids, strict GSAP... | `$SYNC/taste-skill/skills/gpt-tasteskill/SKILL.md` |
| `image-to-code` | Elite website image-to-code skill for Codex. For visually important web tasks, it must first generate the design image(s) itself, deeply analyze them, then implement the website to match them as closely as possible.... | `$SYNC/taste-skill/skills/image-to-code-skill/SKILL.md` |
| `imagegen-frontend-mobile` | Elite mobile app image-generation skill for creating premium, app-native screen concepts and flows. Designed for iOS, Android, and cross-platform mobile products. Prioritizes clean hierarchy, comfortably readable... | `$SYNC/taste-skill/skills/imagegen-frontend-mobile/SKILL.md` |
| `imagegen-frontend-web` | Elite frontend image-direction skill for generating premium, conversion-aware website design references. CRITICAL OUTPUT RULE — generate ONE separate horizontal image FOR EVERY section. A landing page with 8 sections... | `$SYNC/taste-skill/skills/imagegen-frontend-web/SKILL.md` |
| `minimalist-ui` | Clean editorial-style interfaces. Warm monochrome palette, typographic contrast, flat bento grids, muted pastels. No gradients, no heavy shadows. | `$SYNC/taste-skill/skills/minimalist-skill/SKILL.md` |
| `full-output-enforcement` | Overrides default LLM truncation behavior. Enforces complete code generation, bans placeholder patterns, and handles token-limit splits cleanly. Apply to any task requiring exhaustive, unabridged output. | `$SYNC/taste-skill/skills/output-skill/SKILL.md` |
| `redesign-existing-projects` | Upgrades existing websites and apps to premium quality. Audits current design, identifies generic AI patterns, and applies high-end design standards without breaking functionality. Works with any CSS framework or... | `$SYNC/taste-skill/skills/redesign-skill/SKILL.md` |
| `high-end-visual-design` | Teaches the AI to design like a high-end agency. Defines the exact fonts, spacing, shadows, card structures, and animations that make a website feel expensive. Blocks all the common defaults that make AI designs look... | `$SYNC/taste-skill/skills/soft-skill/SKILL.md` |
| `stitch-design-taste` | Semantic Design System Skill for Google Stitch. Generates agent-friendly DESIGN.md files that enforce premium, anti-generic UI standards — strict typography, calibrated color, asymmetric layouts, perpetual... | `$SYNC/taste-skill/skills/stitch-skill/SKILL.md` |
| `design-taste-frontend` | Anti-slop frontend skill for landing pages, portfolios, and redesigns. The agent reads the brief, infers the right design direction, and ships interfaces that do not look templated. Real design systems when... | `$SYNC/taste-skill/skills/taste-skill/SKILL.md` |
| `design-taste-frontend-v1` | The original v1 taste-skill, preserved for projects depending on its exact behavior. The current default is `design-taste-frontend` (v2 experimental), which is a substantial rewrite. Use this v1 install name only if... | `$SYNC/taste-skill/skills/taste-skill-v1/SKILL.md` |
| `banner-design` | Design banners for social media, ads, website heroes, creative assets, and print. Multiple art direction options with optional generated or supplied visuals. Actions: design, create, generate banner. Platforms:... | `$MKT/ui-ux-pro-max-skill/.claude/skills/banner-design/SKILL.md` |
| `brand` | Brand voice, visual identity, messaging frameworks, asset management, brand consistency. Activate for branded content, tone of voice, marketing assets, brand compliance, style guides. | `$MKT/ui-ux-pro-max-skill/.claude/skills/brand/SKILL.md` |
| `design` | Comprehensive design skill: brand identity, design tokens, UI styling, logo generation (55 styles, Gemini, Atlas Cloud, or MuAPI AI), corporate identity program (50 deliverables, CIP mockups), HTML presentations... | `$MKT/ui-ux-pro-max-skill/.claude/skills/design/SKILL.md` |
| `design-system` | Token architecture, component specifications, and slide generation. Three-layer tokens (primitive→semantic→component), CSS variables, spacing/typography scales, component specs, strategic slide creation. Use for... | `$MKT/ui-ux-pro-max-skill/.claude/skills/design-system/SKILL.md` |
| `slides` | Create strategic HTML presentations with Chart.js, design tokens, responsive layouts, copywriting formulas, and contextual slide strategies. | `$MKT/ui-ux-pro-max-skill/.claude/skills/slides/SKILL.md` |
| `ui-styling` | Create beautiful, accessible user interfaces with shadcn/ui components (built on Radix UI + Tailwind), Tailwind CSS utility-first styling, and canvas-based visual designs. Use when building user interfaces,... | `$MKT/ui-ux-pro-max-skill/.claude/skills/ui-styling/SKILL.md` |
| `ui-ux-pro-max` | UI/UX design intelligence for web, mobile, and desktop. This skill should be used when designing, building, reviewing, or fixing interfaces, including pages, components, design systems, accessibility, interaction,... | `$MKT/ui-ux-pro-max-skill/.claude/skills/ui-ux-pro-max/SKILL.md` |
| `web-design-engineer` | Build or redesign polished browser-rendered visual artifacts with HTML/CSS/JavaScript/React: pages, dashboards, prototypes, slide decks, animations, UI mockups, and data visualizations. Use for visual front-end... | `$SYNC/web-design-skills/SKILL.md` |
| `logo-design` | Design, redesign or critique logos, wordmarks, monograms, app icons and favicons — brief, concepts, SVG build, testing, presentation and full logo kit. | `$SYNC/logo-design/skills/logo-design/SKILL.md` |
| `gpt-image-2` | 面向 GPT Image 2 的图像生成 / 编辑技能。可在 3 种环境下使用：(A) Garden 本地模式，通过 OpenAI 兼容接口直接出图并落盘；(B) Host-Native 模式，把本 Skill 当作提示词工程指引，把渲染好的 prompt 交给宿主 Agent 自带的图像工具出图；(C) Advisor 模式，宿主无任何图像工具时退化为高质量 prompt 顾问。涵盖 18 大类、80+ 个结构化模板，覆盖海报... | `$SYNC/image-generation-skills/SKILL.md` |
| `frontend-design` | Guidance for distinctive, intentional visual design when building new UI or reshaping an existing one. Helps with aesthetic direction, typography, and making choices that don't read as templated defaults. | `$SYNC/document-skills/skills/frontend-design/SKILL.md` |
| `web-artifacts-builder` | Suite of tools for creating elaborate, multi-component claude.ai HTML artifacts using modern frontend web technologies (React, Tailwind CSS, shadcn/ui). Use for complex artifacts requiring state management, routing,... | `$SYNC/document-skills/skills/web-artifacts-builder/SKILL.md` |
| `webapp-testing` | Toolkit for interacting with and testing local web applications using Playwright. Supports verifying frontend functionality, debugging UI behavior, capturing browser screenshots, and viewing browser logs. | `$SYNC/document-skills/skills/webapp-testing/SKILL.md` |
| `canvas-design` | Create beautiful visual art in .png and .pdf documents using design philosophy. You should use this skill when the user asks to create a poster, piece of art, design, or other static piece. Create original visual... | `$SYNC/document-skills/skills/canvas-design/SKILL.md` |
| `algorithmic-art` | Creating algorithmic art using p5.js with seeded randomness and interactive parameter exploration. Use this when users request creating art using code, generative art, algorithmic art, flow fields, or particle... | `$SYNC/document-skills/skills/algorithmic-art/SKILL.md` |
| `theme-factory` | Toolkit for styling artifacts with a theme. These artifacts can be slides, docs, reportings, HTML landing pages, etc. There are 10 pre-set themes with colors/fonts that you can apply to any artifact that has been... | `$SYNC/document-skills/skills/theme-factory/SKILL.md` |
| `brand-guidelines` | Applies Anthropic's official brand colors and typography to any sort of artifact that may benefit from having Anthropic's look-and-feel. Use it when brand colors or style guidelines, visual formatting, or company... | `$SYNC/document-skills/skills/brand-guidelines/SKILL.md` |
| `slack-gif-creator` | Knowledge and utilities for creating animated GIFs optimized for Slack. Provides constraints, validation tools, and animation concepts. Use when users request animated GIFs for Slack like "make me a GIF of X doing Y... | `$SYNC/document-skills/skills/slack-gif-creator/SKILL.md` |

### Documents and files

| Skill | Use when | File |
|---|---|---|
| `docx` | Use this skill whenever the user wants to create, read, edit, or manipulate Word documents (.docx files). Triggers include: any mention of 'Word doc', 'word document', '.docx', or requests to produce professional... | `$SYNC/document-skills/skills/docx/SKILL.md` |
| `pdf` | Use this skill whenever the user wants to do anything with PDF files. This includes reading or extracting text/tables from PDFs, combining or merging multiple PDFs into one, splitting PDFs apart, rotating pages,... | `$SYNC/document-skills/skills/pdf/SKILL.md` |
| `pptx` | Use this skill any time a .pptx file is involved in any way — as input, output, or both. This includes: creating slide decks, pitch decks, or presentations; reading, parsing, or extracting text from any .pptx file... | `$SYNC/document-skills/skills/pptx/SKILL.md` |
| `xlsx` | Use this skill any time a spreadsheet file is the primary input or output. This means any task where the user wants to: open, read, edit, or fix an existing .xlsx, .xlsm, .csv, or .tsv file (e.g., adding columns,... | `$SYNC/document-skills/skills/xlsx/SKILL.md` |
| `doc-coauthoring` | Guide users through a structured workflow for co-authoring documentation. Use when user wants to write documentation, proposals, technical specs, decision docs, or similar structured content. This workflow helps... | `$SYNC/document-skills/skills/doc-coauthoring/SKILL.md` |
| `internal-comms` | A set of resources to help me write all kinds of internal communications, using the formats that my company likes to use. Claude should use this skill whenever asked to write some sort of internal communications... | `$SYNC/document-skills/skills/internal-comms/SKILL.md` |
| `markemdown` | Turn PDFs, slides, images, screenshots or docs into one clean Markdown (.md) file (notes, summary, cheat sheet or solutions only) with no chat output and minimal tokens. | `$SYNC/markemdown/skills/markemdown/SKILL.md` |
| `beautiful-article` | 把用户提供的素材（网页 URL / PDF / DOCX / Markdown / 纯文本 / 截图 / 粘贴材料）编辑、设计成一篇美丽的、可离线打开和分享的**单文件 HTML 网页文章**。基于 reacticle 组件协议：不手写裸 HTML/CSS，而用语义组件 + 受主题约束的 Raw 自由层；按 source→规划→双确认→生成→终审→修复的小型 harness 流程推进，默认 100% 信息保留的长文。触发场景：把... | `$SYNC/beautiful-article-skills/SKILL.md` |
| `humanizer` | Rewrite text that sounds AI-generated while keeping the writer's facts, meaning, and voice. Use when editing or reviewing prose for inflated claims, sales language, vague sources, repetitive structure, stock AI... | `$SYNC/humanizer/skills/humanizer/SKILL.md` |
| `remove-ai-marks` | Remove multi-vendor AI provenance marks: invisible Unicode (Layer A), statistical text watermarks via rewrite (Layer B, always offer), and C2PA/EXIF/XMP/container metadata on PNG/JPEG/WebP/SVG/PDF/DOCX/ODT/HTML/MD.... | `$SYNC/remove-ai-marks/skills/remove-ai-marks/SKILL.md` |

### Research and academic writing

| Skill | Use when | File |
|---|---|---|
| `academic-paper` | 12-agent academic paper writing pipeline. 11 modes (full/plan/outline/revision/revision-coach/abstract/lit-review/format-convert/citation-check/disclosure/rebuttal-audit). 6 paper types, 5 citation formats, bilingual... | `$SYNC/academic-research-skills/skills/academic-paper/SKILL.md` |
| `academic-paper-reviewer` | Multi-perspective academic paper review with dynamic reviewer personas. Simulates 5 independent reviewers (EIC + 3 peer reviewers + Devil's Advocate) with field-specific expertise. Supports full review, re-review... | `$SYNC/academic-research-skills/skills/academic-paper-reviewer/SKILL.md` |
| `academic-pipeline` | Orchestrator for the full academic research pipeline: research -> write -> integrity check -> review -> revise -> re-review -> re-revise -> final integrity check -> finalize. Coordinates deep-research,... | `$SYNC/academic-research-skills/skills/academic-pipeline/SKILL.md` |
| `deep-research` | Universal deep research agent team. 13-agent pipeline for rigorous academic research on any topic. 8 modes: full research, quick brief, paper review, lit-review, fact-check, three-way literature scan, Socratic guided... | `$SYNC/academic-research-skills/skills/deep-research/SKILL.md` |
| `paper-orchestra` | Turn an idea write-up and experiment log (plus optional figures) into a compiled, anonymized conference LaTeX paper with verified citations, using Google's PaperOrchestra pipeline. | `$SYNC/paper-orchestra/skills/paper-orchestra/SKILL.md` |
| `research-knowledge-super-skill` | Comprehensive research and knowledge management skill merging Perplexity Computer's research, data exploration, statistical analysis, and visualization skills with Claude Code's tapestry knowledge graphs, article... | `$SYNC/research-knowledge-super-skill/skills/research-knowledge-super-skill/SKILL.md` |
| `graphify` | Use for any question about a codebase, its architecture, file relationships, or project content — especially when graphify-out/ exists, where the question should be treated as a graphify query first. Turns any input... | `$CLAUDE/skills/graphify/SKILL.md` |

### Rust

| Skill | Use when | File |
|---|---|---|
| `coding-guidelines` | Use when asking about Rust code style or best practices. | `$AGENTS/coding-guidelines/SKILL.md` |
| `domain-cli` | Use when building CLI tools. | `$AGENTS/domain-cli/SKILL.md` |
| `domain-cloud-native` | Use when building cloud-native apps. Keywords: kubernetes, k8s, docker, container, grpc, tonic, microservice, service mesh, observability, tracing, metrics, health check, cloud, deployment, 云原生, 微服务, 容器 | `$AGENTS/domain-cloud-native/SKILL.md` |
| `domain-embedded` | Use when developing embedded/no_std Rust. | `$AGENTS/domain-embedded/SKILL.md` |
| `domain-fintech` | Use when building fintech apps. Keywords: fintech, trading, decimal, currency, financial, money, transaction, ledger, payment, exchange rate, precision, rounding, accounting, 金融, 交易系统, 货币, 支付 | `$AGENTS/domain-fintech/SKILL.md` |
| `domain-iot` | Use when building IoT apps. Keywords: IoT, Internet of Things, sensor, MQTT, device, edge computing, telemetry, actuator, smart home, gateway, protocol, 物联网, 传感器, 边缘计算, 智能家居 | `$AGENTS/domain-iot/SKILL.md` |
| `domain-ml` | Use when building ML/AI apps in Rust. Keywords: machine learning, ML, AI, tensor, model, inference, neural network, deep learning, training, prediction, ndarray, tch-rs, burn, candle, 机器学习, 人工智能, 模型推理 | `$AGENTS/domain-ml/SKILL.md` |
| `domain-web` | Use when building web services. | `$AGENTS/domain-web/SKILL.md` |
| `m01-ownership` | CRITICAL: Use for ownership/borrow/lifetime issues. Triggers: E0382, E0597, E0506, E0507, E0515, E0716, E0106, value moved, borrowed value does not live long enough, cannot move out of, use of moved value, ownership,... | `$AGENTS/m01-ownership/SKILL.md` |
| `m02-resource` | CRITICAL: Use for smart pointers and resource management. Triggers: Box, Rc, Arc, Weak, RefCell, Cell, smart pointer, heap allocation, reference counting, RAII, Drop, should I use Box or Rc, when to use Arc vs Rc,... | `$AGENTS/m02-resource/SKILL.md` |
| `m03-mutability` | CRITICAL: Use for mutability issues. Triggers: E0596, E0499, E0502, cannot borrow as mutable, already borrowed as immutable, mut, &mut, interior mutability, Cell, RefCell, Mutex, RwLock, 可变性, 内部可变性, 借用冲突 | `$AGENTS/m03-mutability/SKILL.md` |
| `m04-zero-cost` | CRITICAL: Use for generics, traits, zero-cost abstraction. Triggers: E0277, E0308, E0599, generic, trait, impl, dyn, where, monomorphization, static dispatch, dynamic dispatch, impl Trait, trait bound not satisfied,... | `$AGENTS/m04-zero-cost/SKILL.md` |
| `m05-type-driven` | CRITICAL: Use for type-driven design. Triggers: type state, PhantomData, newtype, marker trait, builder pattern, make invalid states unrepresentable, compile-time validation, sealed trait, ZST, 类型状态, 新类型模式, 类型驱动设计 | `$AGENTS/m05-type-driven/SKILL.md` |
| `m06-error-handling` | CRITICAL: Use for error handling. Triggers: Result, Option, Error, ?, unwrap, expect, panic, anyhow, thiserror, when to panic vs return Result, custom error, error propagation, 错误处理, Result 用法, 什么时候用 panic | `$AGENTS/m06-error-handling/SKILL.md` |
| `m07-concurrency` | CRITICAL: Use for concurrency/async. Triggers: E0277 Send Sync, cannot be sent between threads, thread, spawn, channel, mpsc, Mutex, RwLock, Atomic, async, await, Future, tokio, deadlock, race condition, 并发, 线程, 异步, 死锁 | `$AGENTS/m07-concurrency/SKILL.md` |
| `m09-domain` | CRITICAL: Use for domain modeling. Triggers: domain model, DDD, domain-driven design, entity, value object, aggregate, repository pattern, business rules, validation, invariant, 领域模型, 领域驱动设计, 业务规则 | `$AGENTS/m09-domain/SKILL.md` |
| `m10-performance` | CRITICAL: Use for performance optimization. Triggers: performance, optimization, benchmark, profiling, flamegraph, criterion, slow, fast, allocation, cache, SIMD, make it faster, 性能优化, 基准测试 | `$AGENTS/m10-performance/SKILL.md` |
| `m11-ecosystem` | Use when integrating crates or ecosystem questions. | `$AGENTS/m11-ecosystem/SKILL.md` |
| `m12-lifecycle` | Use when designing resource lifecycles. | `$AGENTS/m12-lifecycle/SKILL.md` |
| `m13-domain-error` | Use when designing domain error handling. | `$AGENTS/m13-domain-error/SKILL.md` |
| `m14-mental-model` | Use when learning Rust concepts. | `$AGENTS/m14-mental-model/SKILL.md` |
| `m15-anti-pattern` | Use when reviewing code for anti-patterns. | `$AGENTS/m15-anti-pattern/SKILL.md` |
| `meta-cognition-parallel` | EXPERIMENTAL: Three-layer parallel meta-cognition analysis. Triggers on: /meta-parallel, 三层分析, parallel analysis, 并行元认知 | `$AGENTS/meta-cognition-parallel/SKILL.md` |
| `rust-call-graph` | Visualize Rust function call graphs using LSP. Triggers on: /call-graph, call hierarchy, who calls, what calls, 调用图, 调用关系, 谁调用了, 调用了谁 | `$AGENTS/rust-call-graph/SKILL.md` |
| `rust-code-navigator` | Navigate Rust code using LSP. Triggers on: /navigate, go to definition, find references, where is defined, 跳转定义, 查找引用, 定义在哪, 谁用了这个 | `$AGENTS/rust-code-navigator/SKILL.md` |
| `rust-daily` | CRITICAL: Use for Rust news and daily/weekly/monthly reports. Triggers on: rust news, rust daily, rust weekly, TWIR, rust blog, Rust 日报, Rust 周报, Rust 新闻, Rust 动态 | `$AGENTS/rust-daily/SKILL.md` |
| `rust-deps-visualizer` | Visualize Rust project dependencies as ASCII art. Triggers on: /deps-viz, dependency graph, show dependencies, visualize deps, 依赖图, 依赖可视化, 显示依赖 | `$AGENTS/rust-deps-visualizer/SKILL.md` |
| `rust-learner` | Use when asking about Rust versions or crate info. | `$AGENTS/rust-learner/SKILL.md` |
| `rust-refactor-helper` | Safe Rust refactoring with LSP analysis. Triggers on: /refactor, rename symbol, move function, extract, 重构, 重命名, 提取函数, 安全重构 | `$AGENTS/rust-refactor-helper/SKILL.md` |
| `rust-router` | CRITICAL: Use for ALL Rust questions including errors, design, and coding. HIGHEST PRIORITY for: 比较, 对比, compare, vs, versus, 区别, difference, 最佳实践, best practice, tokio vs, async-std vs, 比较 tokio, 比较 async, | `$AGENTS/rust-router/SKILL.md` |
| `rust-skill-creator` | Use when creating skills for Rust crates or std library documentation. | `$AGENTS/rust-skill-creator/SKILL.md` |
| `rust-symbol-analyzer` | Analyze Rust project structure using LSP symbols. Triggers on: /symbols, project structure, list structs, list traits, list functions, 符号分析, 项目结构, 列出所有, 有哪些struct | `$AGENTS/rust-symbol-analyzer/SKILL.md` |
| `rust-trait-explorer` | Explore Rust trait implementations using LSP. Triggers on: /trait-impl, find implementations, who implements, trait 实现, 谁实现了, 实现了哪些trait | `$AGENTS/rust-trait-explorer/SKILL.md` |
| `unsafe-checker` | CRITICAL: Use for unsafe Rust code review and FFI. | `$AGENTS/unsafe-checker/SKILL.md` |

### Building tools, MCP servers, skills and plugins

| Skill | Use when | File |
|---|---|---|
| `mcp-builder` | Guide for creating high-quality MCP (Model Context Protocol) servers that enable LLMs to interact with external services through well-designed tools. Use when building MCP servers to integrate external APIs or... | `$SYNC/document-skills/skills/mcp-builder/SKILL.md` |
| `skill-creator` | Create new skills, modify and improve existing skills, and measure skill performance. Use when users want to create a skill from scratch, edit, or optimize an existing skill, run evals to test a skill, benchmark... | `$SYNC/document-skills/skills/skill-creator/SKILL.md` |
| `claude-api` | Reference for the Claude API / Anthropic SDK — model ids, pricing, params, streaming, tool use, MCP, agents, caching, token counting, model migration. | `$SYNC/document-skills/skills/claude-api/SKILL.md` |
| `cowork-plugin-customizer` | Customize a Claude Code plugin for a specific organization's tools and workflows. Use when: customize plugin, set up plugin, configure plugin, tailor plugin, adjust plugin settings, customize plugin connectors,... | `$SYNC/cowork-plugin-management~g2/skills/cowork-plugin-customizer/SKILL.md` |
| `create-cowork-plugin` | Guide users through creating a new plugin from scratch in a cowork session. Use when users want to create a plugin, build a plugin, make a new plugin, develop a plugin, scaffold a plugin, start a plugin from scratch,... | `$SYNC/cowork-plugin-management~g2/skills/create-cowork-plugin/SKILL.md` |

### Personal

| Skill | Use when | File |
|---|---|---|
| `daily-planner` | Plans Aftab's day when he says "plan my day" or dumps today's tasks: a timed plan around his prayer times, routine and deadlines, with what to skip and a carry-over line. | `$SYNC/daily-planner/skills/daily-planner/SKILL.md` |

### Project-local

| Skill | Use when | File |
|---|---|---|
| `brag-slim` | Turn this project or a website URL into a ~20s launch video with music and share copy. Use for "/brag-slim", "make a launch video", "brag about this". | `.agents/skills/brag-slim/SKILL.md` |

### Not portable

These Claude Code skills depend on Claude-only tools or connectors, so other agents should not try them: `built-in-browser`, `chrome-browser`, `computer-use`, `docs`, `google-workspace`, `import-memory`, `morning`, `claude-in-chrome`, `dataviz`, `code-review`, `simplify`, `security-review`, `loop`, `schedule`, `init`, `run`, `update-config`, `plugin-authoring`, `ship`, `steward`.
