# `manju-adam` · 精演动作工艺短剧/漫剧导演 Skill v1.3.0（Seedance 2.0 / 2.5 / 2.6）

融合**老李 V9.0.0 短剧视感文戏底座（激进机位 · 焦段阶梯 · 景别微表情限幅 · 开场 0–2s 边动作边进词 · 禁降速词 · 硬切零余量 · 极简 4 项禁项）**与**武戏/高危/多步核心工艺物理实拍（高密度硬动词 · 双向持续顶牛角力 · 严分 1s 瞬时硬撞与 2–3s 持续工艺形变 · 首镜净原坯与后段成形道具延迟单次引用防倒灌 · 无图路人三级防克隆）**，统一收敛为**原生六段（宿主直连）/ 七段（独立投喂）结构化提示词格式**，并在**分镜完成后自动执行一遍双层校验闸门**。

## 目录结构

```text
manju-adam/
├── SKILL.md                                    # 总控入口：按需加载矩阵、宿主自适应、四大创作铁律
├── README.md                                   # 目录与接入说明
├── references/
│   ├── wenxi-acting-and-blocking.md            # 文戏专精册（轨道 A：短剧视感激进机位、焦段阶梯、景别微表情限幅、0-2s 进词与禁降速词）
│   ├── wuxi-and-craft-direction.md             # 武戏与核心工艺专精册（轨道 B/C：3 拍过渡、双类短镜严分、持续角力、防倒灌）
│   ├── seedance-20-25-format.md                # 原生六段/七段统一模板、Seedance 2.0 vs 2.5/2.6 硬差异表、连续性十二锁、资产与关键帧
│   └── storyboard-and-prompt-gates.md          # 分镜完自动双层校验闸门（Gate-S1/S2）、视频封装闸门（Gate-V1/V2）与审片返修表
└── scripts/
    └── check_manju_gate.py                     # 零依赖 Python 3 自动硬校验闸门脚本（支持 commandsFile JSON / shots JSON / Markdown）
```

## 在小熊AI 中挂载启用

1. 打开小熊AI **Skill 中心**，将本地目录 `D:\workspace\manju-adam`（或其父目录 `D:\workspace`）添加为自定义 Skill 目录；
2. 在项目流程中选择 **Agent + 标准 Skill 流程** 并绑定 `manju-adam`（或在右侧 **AI 导演副驾** 中调用 `manju-adam`）；
3. 支持小熊AI 无头「提取资产 / 生成分镜 / 生成故事板提示词 / 生成视频提示词 / 批量小助手」直跑，分镜完成后自动在草稿工作区运行 `scripts/check_manju_gate.py --stage storyboard` 并完成微创校准后通过 `draft_apply(commandsFile)` 落库。

## 命令行自动校验闸门示例

```bash
# 1. 分镜切段完自动机检（支持 draft_apply commandsFile JSON / shots JSON / Markdown）
python D:/workspace/manju-adam/scripts/check_manju_gate.py --stage storyboard storyboard_batch.json --script ep01.txt --model 2.5 --max-duration 15

# 2. Seedance 2.5 / 2.6 六段视频提示词机检（2.6 与 2.5 共用同一语法）
python D:/workspace/manju-adam/scripts/check_manju_gate.py --stage video video_prompts_25.json --model 2.5
python D:/workspace/manju-adam/scripts/check_manju_gate.py --stage video video_prompts_26.json --model 2.6

# 3. Seedance 2.0 六段视频提示词机检（自动核查 <=15s、禁用 Hit-Stop 微顿词、禁用 <> 音效语法）
python D:/workspace/manju-adam/scripts/check_manju_gate.py --stage video video_prompts_20.json --model 2.0
```
