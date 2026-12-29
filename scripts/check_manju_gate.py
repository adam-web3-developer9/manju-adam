#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
manju-adam 自动双阶段硬校验闸门 (Gate-S1 分镜机检 & Gate-V1 视频提示词机检)

用法示例:
  1. 分镜写完自动校验 (小熊AI draft_apply commandsFile JSON / shots JSON / Markdown):
     python scripts/check_manju_gate.py --stage storyboard storyboard_batch.json --script ep01.txt --model 2.5 --max-duration 15
  2. 视频提示词封装自动校验 (Seedance 2.5 / 2.6 / Seedance 2.0):
     python scripts/check_manju_gate.py --stage video video_prompts_batch.json --model 2.5
     python scripts/check_manju_gate.py --stage video video_prompts_batch.json --model 2.6
     python scripts/check_manju_gate.py --stage video video_prompts_20.md --model 2.0

退出码:
  0 = PASS 或 PASS_WITH_WARN (FAIL == 0，允许落库/交付)
  1 = BLOCKED (FAIL > 0，必须定点微创修复后重跑)
  2 = 参数或输入文件解析错误
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _configure_utf8_io() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass


@dataclass
class Issue:
    severity: str  # "FAIL" | "WARN"
    code: str
    shot_label: str
    message: str


@dataclass
class ShotRecord:
    label: str
    index: int
    duration: Optional[float] = None
    script_content: str = ""
    visual_description: str = ""
    video_prompt: str = ""
    required_assets: List[str] = field(default_factory=list)
    is_partial_patch: bool = False


# ---------------------------------------------------------------------------
# 正则常量库
# ---------------------------------------------------------------------------

RE_SCENE_HEADER = re.compile(
    r"^\s*(?:\d+\s*[-—–.]\s*\d+|第[零一二三四五六七八九十百千万\d]+[集场幕回])\b"
)
RE_CAST_LINE = re.compile(r"^\s*(?:人物|角色|出场人物)\s*[：:]")
RE_ACTION_LINE = re.compile(
    r"^\s*(?:[△▲]|【(?:动作|画面|场景|环境|特写|字幕|花字|音效|转场)】)"
)
RE_SPEAKER_LINE = re.compile(
    r"^\s*([^\s：:（(【\[△▲]{1,16})(?:\s*[（(]([^）)]*)[）)])?\s*[：:]\s*(.+)$"
)
RE_INLINE_PAREN = re.compile(r"[（(][^）)]*[）)]")
RE_VOCAL_CHAR = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

RE_LAZY_WORDS = re.compile(
    r"(?:同上段|同上镜|沿用上镜|延续上段|位置同上|站位同上|（略）|\(略\)|此处省略|参见上文)"
)
RE_RAW_ASSET_ID = re.compile(r"\basset-[A-Za-z0-9_-]{4,}\b")
RE_FAKE_IMG_INDEX = re.compile(r"@图(?:片)?\d+\b")
RE_FACS_CODE_LEAK = re.compile(r"(?:\bAU\d{1,2}[A-Za-z]?\b|〔[痕显极微重]〕)")

# 小镜时间轴头: 支持 00:00-00:03 或 行首 0-3s / 0-3秒 / [0-3秒]
RE_SUBSHOT_MMSS = re.compile(
    r"(?:^|\n)\s*(?:[-*•]\s*)?[\[\【]?(\d{1,2}):(\d{2})(?:\.(\d+))?\s*[-–—~至]\s*(\d{1,2}):(\d{2})(?:\.(\d+))?[\]\】]?"
)
RE_SUBSHOT_SEC = re.compile(
    r"(?:^|\n)\s*(?:[-*•]\s*)?(?:[\[\【]?(?:镜头\s*\d+\s*[·:：]\s*)?)?[\[\【]?(\d+(?:\.\d+)?)\s*(?:s|sec|秒)?\s*[-–—~至]\s*(\d+(?:\.\d+)?)\s*(?:s|sec|秒)[\]\】]?"
)

# 镜内小数子时间戳 (如 "3.7秒起", "1.5秒后", "第2.5秒")
RE_INTRA_DECIMAL_TS = re.compile(
    r"(?:第\s*\d+\.\d+\s*秒|\d+\.\d+\s*秒(?:起|后|时|处|内))"
)
RE_INTERFACE_MARGIN = re.compile(r"(?:(?:余量|预留|末)\s*0\.5\s*秒|接口余量\s*0\.5\s*秒)")
RE_END_STATE_TAIL = re.compile(r"(?:^|\n)\s*(?:段末状态|【接续状态】)\s*[：:]?")
RE_TAIL_FREEZE_EXPLICIT = re.compile(r"(?:尾帧定格承接|首尾帧模式|D锁②)")

# 文戏违规、降速发肉与双挂检测
RE_EMPTY_EMOTION = re.compile(
    r"(?:表情平静|神色复杂|眼神复杂|很是愤怒|十分愤怒|非常震惊|邪魅一笑|面无表情|面无笑意|毫无表情)"
)
RE_WOODEN_ACTING = re.compile(r"(?:人不动|站在原地不动|一动不动地(?:说|开口|盯))")
RE_85MM_CLOSEUP = re.compile(r"(?:85mm|面部极特写|脸部极特写|五官大特写)")
RE_OFFFRAME_HAND = re.compile(
    r"(?:腰间摸|暗撬|手腕暗|裤袋掏|怀里摸|桌下递|背后摸|膝盖|膝头|双膝)"
)
RE_SINGLE_CU = re.compile(r"单人(?:近景|特写|极特写)")
RE_FOCAL_LENGTH = re.compile(r"(?:\b\d{2,3}\s*mm\b|微距|超广角|广角|长焦)")
RE_SLOW_MOTION_WORDS = re.compile(
    r"(?:慢半拍|晚半拍|缓缓|慢慢|慢条斯理|徐徐|停顿片刻)"
)
RE_EYE_LIGHT_SPAM = re.compile(r"(?:(?:瞳中|瞳边|眼中|眼底|眼尾)[^，。；\n]{0,5}(?:天光|冷光|光))")
RE_HEAD_MARGIN_SPAM = re.compile(r"头顶余量")

RE_DEMEANOR_CUES = re.compile(
    r"(?:眉|眼|瞳|睑|目光|视线|眼神|盯|睨|瞥|注视|瞪|颧|颊|唇|嘴|口角|颌|咬肌|喉结|鼻翼|鼻吸|吸气|呼气|屏息|叹气|齿|咬|惊|怒|冷|笑|面红耳赤|心疼|急喊|嘶喊|厉声|沉脸|皱|昂首)"
)
RE_BODY_BUSINESS_CUES = re.compile(
    r"(?:手|指|掌|腕|臂|肩|胸腔|腰|背|步|脚|膝|重心|前倾|后撤|俯身|仰|坐|起身|蹲|跪|推|拉|按|扣|握|攥|捏|搓|摩挲|缠|擦|掂|压|拍|敲|递|接|举|落|停在|骤停|停手|顿住|收住|搁|抵|靠|侧身|微转|摇头|点头)"
)

# 武戏与核心工艺违规检测
RE_CRAFT_DEFORM_VERBS = re.compile(
    r"(?:往复挫|往复磨|猛锉|钢锉|粗锉|锉磨|打磨出|挫出|硬掰|扳弯|弯折|逐圈缠|勒紧缠|缠死|拧紧螺母)"
)
RE_SHOT1_EARLY_GRIND = re.compile(
    r"(?:猛锉|往复挫|往复磨|开始打磨|压石猛磨|挫出尖|磨出尖|硬掰出钩)"
)
RE_WRESTLE_CLAMP = re.compile(
    r"(?:死死咬住|双钳.*咬住|钳口.*咬|夹住.*刃|死死架住|双人夺械|死扣手腕)"
)
RE_PREMATURE_RELEASE = re.compile(
    r"(?:咬出深痕后松脱|松口放开|自行松脱|自行松开|双钳张开松|松脱退开)"
)
RE_C20M_CAMERA_PROSE = re.compile(
    r"(?:起幅，随人物.*落点稳停|焦点全程锁死|摄影机由.*起幅.*落幅)"
)
RE_META_PROP_WORDS = re.compile(
    r"(?:影视道具|舞台道具|圆钝道具|橡胶假刀|替身液|不展示加工|预制假件)"
)
RE_LITERARY_SIMILE = re.compile(
    r"(?:身形如电|脊椎如满弓|如满弓|稳如洪钟|疾如闪电|动若脱兔)"
)
RE_DEAD_TAIL_FRAME = re.compile(
    r"(?:平躺不动\s*[123]\s*秒|静止不动\s*[123]\s*秒|躺平不动)"
)

# 视频提示词六段与版本语法
SIX_SECTIONS = [
    "【场景资产】",
    "【核心人物】",
    "【站位声明】",
    "【时间轴分镜】",
    "【音效】",
    "【强制禁止项】",
]
OPTIONAL_HEADER = "【画幅风格】"

RE_20_FORBIDDEN_HITSTOP = re.compile(
    r"(?:帧微顿|微顿|Hit-Stop|hit-stop|顿挫定格|卡帧震动|阻尼顿挫)"
)
RE_20_FORBIDDEN_FIRSTLAST = re.compile(r"(?:首尾帧|首帧锚定|尾帧定格|尾帧锚定)")
RE_SOUND_ANGLE_TAG = re.compile(r"<[^>\n]+（\d+(?:\.\d+)?s）>")
RE_DIALOGUE_LINE_IN_PROMPT = re.compile(r"台词\s*[：:]\s*([^\n]+)")
RE_DIALOGUE_OUTER_BRACKET = re.compile(r"台词\s*[：:]\s*【")
RE_DIALOGUE_STRUCTURED = re.compile(
    r"(?:^|[：:；;。.\s])(\{[^}\n]{2,24}\}|[^（(\]【\n：:\s]{1,20})\s*[（(]([^）)\n]{2,60})[）)]\s*[：:]\s*[“\"]([^”\"\n]+)[”\"]"
)
RE_QUOTED_TEXT = re.compile(r"[“\"][^”\"\n]*[”\"]")
RE_C19A_NEGATION = re.compile(
    r"(?:严禁|禁止|不要出现|不得出现|切勿|面无笑意|面无表情|毫无表情|没有闲人|没有旁人|没有路人|无旁人|无路人|不戴帽|未戴帽|不穿外套|不看镜头|不要看镜头)"
)
RE_PLATFORM_HIGH_RISK = re.compile(r"(?:裸露|血腥|断肢|爆头|裸体)")
RE_BAN_PINK_ELEPHANT = re.compile(r"(?:分身|克隆|换脸|畸变|多余手指)")
RE_CROSS_SHOT_RESIDUE = re.compile(
    r"(?:仍在.{0,10}(?:半跪|蹲|站|坐|箍|磨)|依然在.{0,10}(?:半跪|蹲|站|坐))"
)

RE_ACTION_TRACK_HINT = re.compile(
    r"(?:轨道\s*[BC]|武戏|文转武|格斗|搏斗|工艺|冲床|钢锉|打磨|硬掰|钳咬|猛扎|急推|Hit-Stop|微顿)"
)

# V07: 无图路人锚定与多人三级防克隆检测
RE_CHAR_REF_SUBJECT = re.compile(r"^(?:@(?:CHR-)?[\u4e00-\u9fa5A-Za-z0-9_-]+|\{(?:角色|人物)[：:][^\}]+\})")
RE_NON_HUMAN_SUBJECT = re.compile(
    r"(?:蟹|狗|犬|狼|熊|虎|狮|蛇|鸟|鹰|马|牛|羊|猪|猫|鼠|虫|鱼|兽|怪|龙|机械臂|机器人|无人机)"
)
RE_VAGUE_CROWD = re.compile(
    r"(?:众人|一众|一群(?:路人|群众|围观|工人|打手|保安|食客|人)|(?:若干|多名|数名|几(?:个|名|位))(?:无图)?(?:路人|群众|围观|工人|打手|保安|护卫|食客|顾客|配角|人))"
)
RE_DISTANT_LARGE_CROWD = re.compile(
    r"(?:远景|背景人群|背景路人|外围群像|外围路人|(?:^|[\s（(，,、：:])(?:[5-9]|[1-9]\d+|[五六七八九十])[余多]?(?:名|个|位)(?:无图|背景|远景|围观)?(?:路人|群众|围观|工人|保安|打手|护卫|食客|顾客|配角|人|村民|宾客|青年|大叔|大妈|市民|游客|行人|员工|学生|士兵|差役|伙计))"
)
RE_SMALL_GROUP_COUNT = re.compile(
    r"(?:[2-4两二三四](?:名|个|位)[\u4e00-\u9fa5]{0,3}(?:路人|配角|工人|保安|打手|护卫|围观|群众|摊主|伙计|青年|大叔|大妈|食客|顾客|员工|宾客|人)|小群像|无图群像|群像)"
)
RE_FACE_HEAD_CUES = re.compile(
    r"(?:十岁|余岁|出头|中年|老年|青年|少年|老汉|大叔|大妈|壮实|微胖|精瘦|瘦高|瘦削|矮胖|敦实|佝偻|"
    r"圆脸|方脸|长脸|国字脸|瓜子脸|鹅蛋脸|宽脸|瘦脸|五官|浓眉|细眉|粗眉|单眼皮|双眼皮|细眼|眼角|皱纹|法令纹|高颧骨|宽鼻|塌鼻|蒜头鼻|厚唇|薄唇|"
    r"胡茬|络腮胡|山羊胡|小胡子|胡须|疤痕|雀斑|胎记|眼镜|墨镜|"
    r"寸头|平头|光头|秃顶|秃发|短发|长发|卷发|马尾|丸子头|盘发|刘海|分头|白发|灰发|花白|染发|鸭舌帽|草帽|安全帽|头巾|发髻|斗笠|头盔)"
)
RE_FINE_FACIAL_DETAIL = re.compile(
    r"(?:浓眉|细眉|粗眉|柳叶眉|单眼皮|双眼皮|丹凤眼|桃花眼|高鼻梁|蒜头鼻|鹰钩鼻|塌鼻|厚唇|薄唇|樱桃嘴|法令纹|鱼尾纹|瓜子脸|鹅蛋脸|国字脸|雀斑|胎记|酒窝)"
)
RE_CLOTHING_CUES = re.compile(
    r"(?:外套|夹克|风衣|大衣|棉服|羽绒服|冲锋衣|卫衣|毛衣|针织衫|衬衫|T恤|背心|汗衫|马甲|西装|工装|工服|制服|校服|长衫|长袍|短打|布衣|襦裙|旗袍|围裙|长裤|短裤|工装裤|牛仔裤|长裙|短裙|外衣|上衣|大褂|铠甲|披风|罩衫|"
    r"米白|米黄|土黄|鹅黄|卡其|深蓝|藏蓝|浅蓝|宝蓝|天蓝|靛蓝|深绿|暗绿|墨绿|军绿|草绿|酒红|暗红|砖红|枣红|深褐|浅褐|棕色|咖啡|驼色|橙色|紫色|粉色|黑衣|白衣|灰衣|蓝衣|黄衣|红衣|绿衣|条纹|格子|印花|洗白|褪色|旧化|敞怀|卷袖|补丁|油渍)"
)
RE_UNIFORM_HINT = re.compile(
    r"(?:统一|同款|相同).{0,6}(?:制服|工服|工装|校服|铠甲|军装|工作服|保安服|衣)"
)
RE_UNIFORM_DIFF_CUES = re.compile(
    r"(?:高矮|壮瘦|微胖|精瘦|壮实|老瘦|秃顶|秃发|寸头|平头|光头|胡茬|络腮胡|胡须|眼镜|鸭舌帽|安全帽|敞怀|卷袖|卷起袖|斜挎|脏渍|旧化|补丁|背影|侧影)"
)
RE_PER_PERSON_BREAKDOWN = re.compile(
    r"(?:左侧.*右侧|左.*右|其一.*其二|一人.*另一人|甲.*乙|①.*②|1[、.．].*2[、.．]|[；;])"
)
RE_DISTANT_ORIENT_DEFOCUS = re.compile(
    r"(?:背影|侧影|背侧影|背向|侧向|虚焦|散焦|浅景深|低头走动|缓步走动|行进)"
)
RE_COLOR_WORDS = re.compile(
    r"(?:米白|米黄|土黄|鹅黄|卡其|深蓝|藏蓝|浅蓝|宝蓝|天蓝|靛蓝|深绿|暗绿|墨绿|军绿|草绿|酒红|暗红|砖红|枣红|深褐|浅褐|咖啡|驼色|黑|白|灰|蓝|绿|红|黄|褐|棕|橙|紫|粉)"
)
RE_PASSERBY_BARE = re.compile(r"路人")


# ---------------------------------------------------------------------------
# 输入解析 (JSON commandsFile / shots JSON / Markdown)
# ---------------------------------------------------------------------------

def _coerce_float(val: Any) -> Optional[float]:
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        m = re.search(r"(\d+(?:\.\d+)?)", val.strip())
        if m:
            return float(m.group(1))
    return None


def _shot_from_dict(d: Dict[str, Any], idx: int, partial: bool = False) -> ShotRecord:
    shot_id = (
        d.get("shotNumber")
        or d.get("shotId")
        or d.get("id")
        or d.get("index")
        or f"#{idx}"
    )
    req = d.get("requiredAssets") or []
    if isinstance(req, list):
        req_names = [
            (x.get("name") if isinstance(x, dict) else str(x)).strip()
            for x in req
            if x
        ]
    else:
        req_names = []
    return ShotRecord(
        label=f"分镜{shot_id}",
        index=idx,
        duration=_coerce_float(d.get("duration")),
        script_content=str(d.get("scriptContent") or "").strip(),
        visual_description=str(d.get("visualDescription") or "").strip(),
        video_prompt=str(d.get("videoPrompt") or "").strip(),
        required_assets=req_names,
        is_partial_patch=partial,
    )


def load_shots_from_json(data: Any) -> List[ShotRecord]:
    shots: List[ShotRecord] = []
    if isinstance(data, dict):
        if "commands" in data and isinstance(data["commands"], list):
            return load_shots_from_json(data["commands"])
        if "shots" in data and isinstance(data["shots"], list):
            for i, item in enumerate(data["shots"], 1):
                if isinstance(item, dict):
                    shots.append(_shot_from_dict(item, i))
            return shots
        # 单个分镜对象
        if any(k in data for k in ("scriptContent", "visualDescription", "videoPrompt")):
            return [_shot_from_dict(data, 1)]

    if isinstance(data, list):
        idx = 1
        for item in data:
            if not isinstance(item, dict):
                continue
            op = item.get("op") or item.get("type")
            if op in ("replaceEpisodeShots", "insertShots") and isinstance(
                item.get("shots"), list
            ):
                for s in item["shots"]:
                    if isinstance(s, dict):
                        shots.append(_shot_from_dict(s, idx))
                        idx += 1
            elif op in ("patchShot", "updateShot"):
                patch = (
                    item.get("fields")
                    if isinstance(item.get("fields"), dict)
                    else (item.get("patch") if isinstance(item.get("patch"), dict) else item)
                )
                merged = dict(patch)
                if "shotId" in item and "shotId" not in merged:
                    merged["shotId"] = item["shotId"]
                is_partial = "scriptContent" not in merged or "duration" not in merged
                shots.append(_shot_from_dict(merged, idx, partial=is_partial))
                idx += 1
            elif any(
                k in item
                for k in ("scriptContent", "visualDescription", "videoPrompt", "duration")
            ):
                shots.append(_shot_from_dict(item, idx))
                idx += 1
    return shots


def load_shots_from_markdown(text: str, stage: str) -> List[ShotRecord]:
    # 按二级/三级分镜标题切块；若无标题则整篇作为单段
    heading_re = re.compile(
        r"(?:^|\n)#{2,3}\s*(?:分镜|段|镜头段|Shot)\s*([0-9A-Za-z_-]+)[^\n]*"
    )
    matches = list(heading_re.finditer(text))
    blocks: List[Tuple[str, str]] = []
    if matches:
        for i, m in enumerate(matches):
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            blocks.append((f"分镜{m.group(1)}", text[start:end].strip()))
    else:
        blocks.append(("分镜1", text.strip()))

    shots: List[ShotRecord] = []
    for idx, (label, body) in enumerate(blocks, 1):
        dur_m = re.search(
            r"(?:时长|duration|总时长)\s*[：:=]\s*(\d+(?:\.\d+)?)\s*(?:s|秒)?",
            body,
            re.IGNORECASE,
        )
        duration = float(dur_m.group(1)) if dur_m else None
        if duration is None:
            # 从【时间轴分镜】末尾推算
            mmss = list(RE_SUBSHOT_MMSS.finditer(body))
            if mmss:
                last = mmss[-1]
                duration = int(last.group(4)) * 60 + int(last.group(5))

        script_m = re.search(
            r"(?:剧本原文|scriptContent)\s*[：:]\s*(.+?)(?=\n(?:画面与调度|visualDescription|【画幅风格】|【场景资产】|$))",
            body,
            re.DOTALL,
        )
        script_content = script_m.group(1).strip() if script_m else ""

        if stage == "video":
            # 提取从【画幅风格】或【场景资产】开始的正文
            sec_start = body.find("【画幅风格】")
            if sec_start < 0:
                sec_start = body.find("【场景资产】")
            vp = body[sec_start:].strip() if sec_start >= 0 else body.strip()
            shots.append(
                ShotRecord(
                    label=label,
                    index=idx,
                    duration=duration,
                    script_content=script_content,
                    video_prompt=vp,
                )
            )
        else:
            shots.append(
                ShotRecord(
                    label=label,
                    index=idx,
                    duration=duration,
                    script_content=script_content or body,
                    visual_description=body,
                )
            )
    return shots


def load_input_shots(path: Path, stage: str) -> List[ShotRecord]:
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        return load_shots_from_json(data)
    return load_shots_from_markdown(raw, stage)


# ---------------------------------------------------------------------------
# 剧本台词与 △ 非发声行解析
# ---------------------------------------------------------------------------

def extract_script_vocal_and_action(script_text: str) -> Tuple[List[str], List[str], int]:
    """返回 (发声台词原文片段列表, △纯动作行片段列表, 纯发声字数)."""
    vocal_segments: List[str] = []
    action_segments: List[str] = []
    for raw_line in script_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if RE_SCENE_HEADER.match(line) or RE_CAST_LINE.match(line):
            continue
        if RE_ACTION_LINE.match(line):
            cleaned = re.sub(r"^[△▲]\s*|^【[^】]+】\s*", "", line).strip()
            if cleaned:
                action_segments.append(cleaned)
            continue
        # 旁白/OS/VO 标记行
        if line.startswith(("【旁白】", "【画外音】", "【OS】", "【VO】")):
            spoken = re.sub(r"^【[^】]+】\s*[：:]?\s*", "", line)
            spoken = RE_INLINE_PAREN.sub("", spoken).strip()
            if spoken:
                vocal_segments.append(spoken)
            continue
        m = RE_SPEAKER_LINE.match(line)
        if m:
            speaker = m.group(1).strip()
            if speaker in ("场景", "地点", "时间", "人物", "道具", "动作", "画面", "备注"):
                continue
            spoken = RE_INLINE_PAREN.sub("", m.group(3)).strip()
            spoken = spoken.strip("“”\"'")
            if spoken:
                vocal_segments.append(spoken)

    vocal_chars = sum(len(RE_VOCAL_CHAR.findall(seg)) for seg in vocal_segments)
    return vocal_segments, action_segments, vocal_chars


def normalize_script_body_lines(text: str) -> List[str]:
    lines: List[str] = []
    for raw in text.splitlines():
        s = re.sub(r"\s+", "", raw.strip())
        if not s:
            continue
        if RE_SCENE_HEADER.match(raw) or RE_CAST_LINE.match(raw):
            continue
        lines.append(s)
    return lines


# ---------------------------------------------------------------------------
# 小镜时间轴解析与公共雷达 (S03 - S06)
# ---------------------------------------------------------------------------

@dataclass
class SubShot:
    index: int
    start: float
    end: float
    body: str


def parse_subshots(timeline_text: str) -> List[SubShot]:
    mmss_matches = list(RE_SUBSHOT_MMSS.finditer(timeline_text))
    subshots: List[SubShot] = []
    if mmss_matches:
        for i, m in enumerate(mmss_matches):
            s_min, s_sec, s_frac = int(m.group(1)), int(m.group(2)), m.group(3)
            e_min, e_sec, e_frac = int(m.group(4)), int(m.group(5)), m.group(6)
            start = s_min * 60 + s_sec + (float(f"0.{s_frac}") if s_frac else 0.0)
            end = e_min * 60 + e_sec + (float(f"0.{e_frac}") if e_frac else 0.0)
            body_start = m.end()
            body_end = (
                mmss_matches[i + 1].start()
                if i + 1 < len(mmss_matches)
                else len(timeline_text)
            )
            subshots.append(
                SubShot(
                    index=i + 1,
                    start=start,
                    end=end,
                    body=timeline_text[body_start:body_end].strip(),
                )
            )
        return subshots

    sec_matches = list(RE_SUBSHOT_SEC.finditer(timeline_text))
    for i, m in enumerate(sec_matches):
        start = float(m.group(1))
        end = float(m.group(2))
        body_start = m.end()
        body_end = (
            sec_matches[i + 1].start() if i + 1 < len(sec_matches) else len(timeline_text)
        )
        subshots.append(
            SubShot(
                index=i + 1,
                start=start,
                end=end,
                body=timeline_text[body_start:body_end].strip(),
            )
        )
    return subshots


def check_subshots_and_radars(
    shot_label: str,
    full_text: str,
    timeline_text: str,
    expected_duration: Optional[float],
    required_assets: List[str],
    issues: List[Issue],
) -> None:
    is_action_track = bool(RE_ACTION_TRACK_HINT.search(full_text))
    subshots = parse_subshots(timeline_text)

    if not subshots:
        issues.append(
            Issue(
                "FAIL",
                "S03",
                shot_label,
                "未解析到段内小镜时间轴（须使用 `00:00-00:03` 或行首 `0-3秒` 明确标注每镜起止秒数）。",
            )
        )
    else:
        if abs(subshots[0].start - 0.0) > 0.01:
            issues.append(
                Issue(
                    "FAIL",
                    "S03",
                    shot_label,
                    f"首镜起点必须从 0 秒开始，当前为 {subshots[0].start:g}s。",
                )
            )
        durations: List[float] = []
        for i, ss in enumerate(subshots):
            seg_dur = round(ss.end - ss.start, 3)
            durations.append(seg_dur)
            if seg_dur <= 0:
                issues.append(
                    Issue(
                        "FAIL",
                        "S03",
                        shot_label,
                        f"小镜{ss.index} 时间区间无效 ({ss.start:g}s -> {ss.end:g}s)。",
                    )
                )
            elif seg_dur < 1.0 - 1e-6:
                issues.append(
                    Issue(
                        "FAIL",
                        "S04",
                        shot_label,
                        f"小镜{ss.index} 时长仅 {seg_dur:g}s（严禁 <1.0s 闪碎微镜）。",
                    )
                )
            if i > 0 and abs(ss.start - subshots[i - 1].end) > 0.05:
                issues.append(
                    Issue(
                        "FAIL",
                        "S03",
                        shot_label,
                        f"小镜{i} 终点 ({subshots[i - 1].end:g}s) 与小镜{ss.index} 起点 ({ss.start:g}s) 断档或重叠。",
                    )
                )

        if expected_duration is not None and abs(subshots[-1].end - expected_duration) > 0.05:
            issues.append(
                Issue(
                    "FAIL",
                    "S03",
                    shot_label,
                    f"末镜终点 ({subshots[-1].end:g}s) 与本段总时长 duration ({expected_duration:g}s) 不闭合。",
                )
            )

        # C13 反节拍器检查 (同段 >=4 镜时严禁 >=75% 完全同秒数)
        if len(durations) >= 4:
            counts: Dict[float, int] = {}
            for d in durations:
                counts[d] = counts.get(d, 0) + 1
            most_dur, most_cnt = max(counts.items(), key=lambda kv: kv[1])
            ratio = most_cnt / len(durations)
            if ratio >= 0.75:
                issues.append(
                    Issue(
                        "WARN",
                        "S03-C13",
                        shot_label,
                        f"反节拍器提醒：{len(durations)} 个小镜中有 {most_cnt} 镜同为 {most_dur:g}s，建议按起势/标点/角力/余波拉开快慢落差。",
                    )
                )

        # 多工序段整体识别 (全段含原坯/工具切削到成型特征)
        is_multistep_craft = bool(
            re.search(r"(?:原坯|原材|平钝|毛坯)", full_text)
            and RE_CRAFT_DEFORM_VERBS.search(timeline_text)
        )

        # 逐小镜文武专项雷达
        focal_present_count = 0
        for ss in subshots:
            seg_dur = round(ss.end - ss.start, 3)
            head_line = ss.body.splitlines()[0] if ss.body else ""
            if RE_FOCAL_LENGTH.search(head_line):
                focal_present_count += 1
            body_no_margin = RE_INTERFACE_MARGIN.sub("", ss.body)
            if RE_INTRA_DECIMAL_TS.search(body_no_margin):
                sev = "FAIL" if is_action_track else "WARN"
                issues.append(
                    Issue(
                        sev,
                        "S03",
                        shot_label,
                        f"小镜{ss.index} 内含小数子时间戳（如 X.X秒起/后），易诱发反重力慢动作，请直接用连续硬动词表达。",
                    )
                )

            # 文戏双挂检测: 若该小镜含画内开口台词
            has_spoken_dialogue = False
            visual_part = ss.body
            m_dl = RE_DIALOGUE_LINE_IN_PROMPT.search(ss.body)
            if m_dl:
                dl_val = m_dl.group(1).strip()
                if not re.match(r"^无[。.\s]*$", dl_val):
                    has_spoken_dialogue = True
                visual_part = ss.body[: m_dl.start()]
            elif re.search(r"台词\s*[：:]\s*【", ss.body):
                has_spoken_dialogue = True

            if has_spoken_dialogue:
                has_demeanor = bool(RE_DEMEANOR_CUES.search(visual_part))
                has_business = bool(RE_BODY_BUSINESS_CUES.search(visual_part))
                if not (has_demeanor and has_business):
                    missing = []
                    if not has_demeanor:
                        missing.append("具体可见面部/眼神神态")
                    if not has_business:
                        missing.append("具体身体动作/手头活(Business)")
                    issues.append(
                        Issue(
                            "FAIL",
                            "S04",
                            shot_label,
                            f"小镜{ss.index} 含画内台词但缺少【{' + '.join(missing)}】同镜双挂（严禁站桩干念）。",
                        )
                    )

            if RE_85MM_CLOSEUP.search(visual_part) and RE_OFFFRAME_HAND.search(
                visual_part
            ):
                issues.append(
                    Issue(
                        "FAIL",
                        "S04",
                        shot_label,
                        f"小镜{ss.index} 为 85mm/面部极特写，严禁塞入画外手部或胸部以下动作（如膝盖/腿脚/腰间动作，须改中景或单拆局部特写）。",
                    )
                )

            if RE_SINGLE_CU.search(visual_part) and "前景" in visual_part:
                issues.append(
                    Issue(
                        "FAIL",
                        "S04",
                        shot_label,
                        f"小镜{ss.index} 为单人近景/特写，严禁出现“前景”二字（C20f 易在边缘多召出虚焦幽灵人头）。",
                    )
                )

            # S05: 持续形变工艺严禁压进 <=1s
            if seg_dur <= 1.2 and RE_CRAFT_DEFORM_VERBS.search(visual_part):
                issues.append(
                    Issue(
                        "FAIL",
                        "S05",
                        shot_label,
                        f"小镜{ss.index} 时长仅 {seg_dur:g}s 却包含持续工艺形变动作（磨削/硬掰/缠紧必须给足 2–3s，1–2s 仅限瞬时硬撞标点）。",
                    )
                )

            # S05: 多工序首镜 (0s起) 严禁提前开磨
            if (
                is_multistep_craft
                and ss.index == 1
                and RE_SHOT1_EARLY_GRIND.search(visual_part)
            ):
                issues.append(
                    Issue(
                        "FAIL",
                        "S05",
                        shot_label,
                        "多工序首镜（0–2s）严禁提前开磨/开掰！首镜只准展示强几何平钝未加工原坯与抽工具就位。",
                    )
                )

            # S05: 近身钳咬/夺械角力镜严禁同镜写松脱结果态
            if RE_WRESTLE_CLAMP.search(visual_part) and RE_PREMATURE_RELEASE.search(
                visual_part
            ):
                issues.append(
                    Issue(
                        "FAIL",
                        "S05",
                        shot_label,
                        f"小镜{ss.index} 近身角力/钳咬同镜写了提前松脱泄力（须保持双向持续顶牛至镜尾，在下镜首句写挣脱反作用力）。",
                    )
                )

        # 短剧视感与防发肉提醒 (v1.3.0: 焦段 / 降速词 / 高频微雕 / 硬切余量)
        if len(subshots) >= 3 and focal_present_count < len(subshots) / 2:
            issues.append(
                Issue(
                    "WARN",
                    "S04-FOCAL",
                    shot_label,
                    f"多数镜行头缺少焦段标注（仅 {focal_present_count}/{len(subshots)} 镜含焦段；建议在镜行头标明 24mm/35mm/50mm/85mm/100mm 焦段阶梯，压迫大仰角与特写冲击更稳）。",
                )
            )

    # 全段文本扫描 (S04 / S05 / S06)
    director_text_no_quotes = RE_QUOTED_TEXT.sub('""', full_text)

    if not RE_TAIL_FREEZE_EXPLICIT.search(director_text_no_quotes):
        if RE_INTERFACE_MARGIN.search(timeline_text) or RE_END_STATE_TAIL.search(timeline_text):
            issues.append(
                Issue(
                    "WARN",
                    "S03-HARDCUT-TAIL",
                    shot_label,
                    "默认换机位硬切模式不建议在末尾写 `末0.5秒接口余量` 或静态 `段末状态`（易拖慢尾镜动作并白占字数，请演满动作直接硬切，交接信息写到下一段【站位声明】）。",
                )
            )

    slow_hits = RE_SLOW_MOTION_WORDS.findall(director_text_no_quotes)
    if len(slow_hits) >= 2:
        issues.append(
            Issue(
                "WARN",
                "S04-SLOW-WORDS",
                shot_label,
                f"正文高频出现降速词 {len(slow_hits)} 次（{', '.join(dict.fromkeys(slow_hits))}），极易把动作/反应拉肉，请改用干脆实意动词（骤然/利落/径直/干脆）。",
            )
        )

    eye_light_hits = RE_EYE_LIGHT_SPAM.findall(director_text_no_quotes)
    if len(eye_light_hits) >= 4:
        issues.append(
            Issue(
                "WARN",
                "S04-EYE-SPAM",
                shot_label,
                f"正文高频复读瞳孔/眼底光效 {len(eye_light_hits)} 次（易抢占大动作与构图权重；眼神光仅在关键 85mm 情感特写按需用 1–2 次）。",
            )
        )

    margin_hits = RE_HEAD_MARGIN_SPAM.findall(director_text_no_quotes)
    if len(margin_hits) >= 2:
        issues.append(
            Issue(
                "WARN",
                "S04-HEAD-MARGIN",
                shot_label,
                f"正文重复出现「头顶余量」{len(margin_hits)} 次（仅在俯身低位易裁头单镜按需使用，严禁当套话放镜首削弱压迫感）。",
            )
        )

    m_emp = RE_EMPTY_EMOTION.search(director_text_no_quotes)
    if m_emp:
        issues.append(
            Issue(
                "FAIL",
                "S04",
                shot_label,
                f"命中空泛或带笑词根情绪标签“{m_emp.group(0)}”（须改写 FACS 四区可见肌肉联动）。",
            )
        )

    m_wood = RE_WOODEN_ACTING.search(director_text_no_quotes)
    if m_wood:
        issues.append(
            Issue(
                "FAIL",
                "S04",
                shot_label,
                f"命中站桩木偶描写“{m_wood.group(0)}”（须挂上手头活或重心微动作）。",
            )
        )

    for regex, code, desc in (
        (RE_C20M_CAMERA_PROSE, "S05", "C20m 相机起幅/焦点/落点理论说明书废话"),
        (RE_META_PROP_WORDS, "S05", "片外制片/假道具回避词"),
        (RE_LITERARY_SIMILE, "S05", "C20c 抽象文学比喻词（易召出字面真弓/真钟幻觉）"),
        (RE_DEAD_TAIL_FRAME, "S05", "末镜长静态躺平死帧（须改留 0.5 秒动态余波接口）"),
        (RE_RAW_ASSET_ID, "S06", "内部数据库裸资产 ID（须用正式资产名）"),
        (RE_FAKE_IMG_INDEX, "S06", "无资产名的纯数字 @图N 假图号（须用 @正式资产名）"),
        (RE_FACS_CODE_LEAK, "S06", "FACS 内部编码泄漏（正文只准写中文肌肉画面）"),
    ):
        m = regex.search(director_text_no_quotes)
        if m:
            issues.append(
                Issue("FAIL", code, shot_label, f"命中禁用写法【{desc}】：“{m.group(0)}”。")
            )

    for asset_item in required_assets:
        if RE_RAW_ASSET_ID.search(asset_item):
            issues.append(
                Issue(
                    "FAIL",
                    "S06",
                    shot_label,
                    f"requiredAssets 含裸 ID “{asset_item}”（必须填正式资产名）。",
                )
            )


# ---------------------------------------------------------------------------
# Stage 1: 分镜阶段闸门 (--stage storyboard)
# ---------------------------------------------------------------------------

def validate_storyboard_stage(
    shots: List[ShotRecord],
    model: str,
    max_duration: int,
    source_script_path: Optional[Path],
) -> List[Issue]:
    issues: List[Issue] = []
    min_dur = 4 if model in ("2.5", "2.6") else 3

    for shot in shots:
        # S01: 必填字段与零偷懒词
        if not shot.is_partial_patch and not shot.script_content:
            issues.append(
                Issue("FAIL", "S01", shot.label, "scriptContent 为空，严禁丢弃源剧本原文。")
            )
        if not shot.visual_description:
            issues.append(
                Issue("FAIL", "S01", shot.label, "visualDescription 为空。")
            )
            continue

        for field_name, content in (
            ("scriptContent", shot.script_content),
            ("visualDescription", shot.visual_description),
        ):
            m_lazy = RE_LAZY_WORDS.search(content)
            if m_lazy:
                issues.append(
                    Issue(
                        "FAIL",
                        "S01",
                        shot.label,
                        f"{field_name} 含偷懒省略词“{m_lazy.group(0)}”（须全量写清原文与固定空间锚点）。",
                    )
                )

        # S02: 时长范围与剪映同口径发声语速
        if shot.duration is None:
            if not shot.is_partial_patch:
                issues.append(
                    Issue("FAIL", "S02", shot.label, "缺少整数秒 duration 字段。")
                )
        else:
            if abs(shot.duration - round(shot.duration)) > 1e-6:
                issues.append(
                    Issue(
                        "FAIL",
                        "S02",
                        shot.label,
                        f"duration ({shot.duration}) 必须为整数秒。",
                    )
                )
            if shot.duration < min_dur or shot.duration > max_duration:
                issues.append(
                    Issue(
                        "FAIL",
                        "S02",
                        shot.label,
                        f"duration ({shot.duration:g}s) 超出 Seedance {model} 允许窗口 [{min_dur}s, {max_duration}s]。",
                    )
                )

        # 检查画内台词是否误加外层【】（Seedance 会将【】解析为画面字幕）
        if RE_DIALOGUE_OUTER_BRACKET.search(shot.visual_description):
            issues.append(
                Issue(
                    "FAIL",
                    "S02",
                    shot.label,
                    "画内台词严禁用外层【】包裹（Seedance 会将【】识别为画面字幕），请改写为 `台词：角色名（语气）：\"原文\"`。",
                )
            )

        if shot.script_content and shot.duration and shot.duration > 0:
            vocal_segs, action_segs, vocal_chars = extract_script_vocal_and_action(
                shot.script_content
            )
            cps = vocal_chars / shot.duration
            if cps > 5.8:
                issues.append(
                    Issue(
                        "FAIL",
                        "S02",
                        shot.label,
                        f"纯发声台词 {vocal_chars} 字 / {shot.duration:g}s = {cps:.2f} 字/秒 > 5.8 字/秒上限（必吞字炸轨，请拆镜或增加秒数，严禁删台词）。",
                    )
                )
            elif (
                vocal_chars >= 6
                and not action_segs
                and not RE_ACTION_TRACK_HINT.search(shot.visual_description)
                and cps < 2.2
            ):
                issues.append(
                    Issue(
                        "WARN",
                        "S02",
                        shot.label,
                        f"纯对白语速 {cps:.2f} 字/秒 (<2.2 字/秒)，请确认镜内是否有充足手头活/走位/听戏反应支撑，避免空拖时长。",
                    )
                )

            # 检查 △ 动作行是否被误转进台词朗读
            quoted_in_vis = " ".join(
                m.group(3)
                for m in RE_DIALOGUE_STRUCTURED.finditer(shot.visual_description)
            )
            if quoted_in_vis:
                for act in action_segs:
                    # 取 △ 行中长度 >=6 的无引号片段比对
                    act_no_q = RE_QUOTED_TEXT.sub("", act).strip("，。！？；：,. ")
                    if len(act_no_q) >= 6 and act_no_q in quoted_in_vis:
                        issues.append(
                            Issue(
                                "FAIL",
                                "S02",
                                shot.label,
                                f"严禁把 △ 纯动作/心理描写“{act_no_q[:18]}...”塞进【台词】朗读！",
                            )
                        )

        # S03 - S06 雷达
        check_subshots_and_radars(
            shot_label=shot.label,
            full_text=shot.visual_description,
            timeline_text=shot.visual_description,
            expected_duration=shot.duration,
            required_assets=shot.required_assets,
            issues=issues,
        )

    # 若提供源剧本文件，做整集逐行保真核对
    if source_script_path is not None and shots:
        src_text = source_script_path.read_text(encoding="utf-8-sig")
        src_lines = normalize_script_body_lines(src_text)
        merged_shots_script = "\n".join(s.script_content for s in shots)
        merged_norm = re.sub(r"\s+", "", merged_shots_script)
        for idx_line, s_line in enumerate(src_lines, 1):
            if s_line and s_line not in merged_norm:
                issues.append(
                    Issue(
                        "FAIL",
                        "S01",
                        "整集原文核对",
                        f"源剧本第 {idx_line} 条正文未在分镜 scriptContent 中逐字保留：“{s_line[:28]}...”。",
                    )
                )

    return issues


# ---------------------------------------------------------------------------
# Stage 3: 视频提示词阶段闸门 (--stage video)
# ---------------------------------------------------------------------------

def split_six_sections(prompt: str) -> Tuple[Dict[str, str], List[str]]:
    """切分原生六段（加可选【画幅风格】），返回 (sections_map, order_found)."""
    headers = [OPTIONAL_HEADER] + SIX_SECTIONS
    positions: List[Tuple[int, str]] = []
    for h in headers:
        pos = prompt.find(h)
        if pos >= 0:
            positions.append((pos, h))
    positions.sort(key=lambda x: x[0])

    sections: Dict[str, str] = {}
    order_found = [h for _, h in positions]
    for i, (pos, h) in enumerate(positions):
        start = pos + len(h)
        end = positions[i + 1][0] if i + 1 < len(positions) else len(prompt)
        sections[h] = prompt[start:end].strip()
    return sections, order_found


def extract_declared_assets_from_scene(scene_sec: str) -> Tuple[List[str], List[str]]:
    """从【场景资产】提取 (全部道具/场景正式名列表, 标注为后段/末段成型的道具正式名列表)."""
    all_props: List[str] = []
    late_formed_props: List[str] = []

    # 匹配 @资产名（...） 或 @PRP-资产名（...） 或 {物品:资产名}（...）
    pattern = re.compile(
        r"(?:@(?:PRP-|SCN-|CHR-)?([\u4e00-\u9fa5A-Za-z0-9_-]{2,24})|\{(?:物品|道具|场景|角色)[：:]([^\}]{2,24})\})(?:\s*[（(]([^）)]*)[）)])?"
    )
    for m in pattern.finditer(scene_sec):
        name = (m.group(1) or m.group(2) or "").strip()
        note = (m.group(3) or "").strip()
        if not name or name.endswith("音色"):
            continue
        if name not in all_props:
            all_props.append(name)
        if note and re.search(
            r"(?:仅于末段|末段合体|末段成型|末镜成型|原坯态|0秒为分离)", note
        ):
            if name not in late_formed_props:
                late_formed_props.append(name)
    return all_props, late_formed_props


def count_asset_citations(text: str, asset_name: str) -> int:
    esc = re.escape(asset_name)
    pat = re.compile(
        rf"(?:@(?:PRP-|CHR-|SCN-)?{esc}(?![\u4e00-\u9fa5A-Za-z0-9_-])|\{{(?:物品|道具|角色|场景)[：:]{esc}\}})"
    )
    return len(pat.findall(text))


def check_unreferenced_characters_v07(
    shot_label: str,
    char_sec: str,
    timeline_sec: str,
    issues: List[Issue],
) -> None:
    """V07: 无图路人锚定与多人三级防克隆校验."""
    timeline_no_quotes = RE_QUOTED_TEXT.sub('""', timeline_sec)
    has_solo_passerby = False

    raw_lines = [ln.strip() for ln in char_sec.splitlines() if ln.strip()]
    for raw_line in raw_lines:
        entry = re.sub(r"^(?:[-*•·]|\d+[.、)])\s*", "", raw_line).strip()
        if not entry:
            continue
        if re.match(r"^(?:无[。.\s]*|无其他(?:人物|角色)|本段仅.{0,20}单人入画)", entry):
            continue

        # 跳过已绑定参考图的角色（先对完整 entry 匹配，避免 `{角色:名}` 被冒号提前切碎）
        if RE_CHAR_REF_SUBJECT.match(entry):
            continue

        subject = re.split(r"[（(：:·]", entry, maxsplit=1)[0].strip()

        is_ref_bound = (
            bool(re.search(r"(?:面部骨相|外观|造型)[^；。\n]{0,14}以参考图锁定", entry))
            and "无参考图" not in entry
            and "无图" not in entry
        )
        if is_ref_bound:
            continue

        # 跳过非人类动物/机械体
        if RE_NON_HUMAN_SUBJECT.search(subject):
            continue

        # 1. 严查多人打包泛称
        m_vague = RE_VAGUE_CROWD.search(entry)
        if m_vague:
            issues.append(
                Issue(
                    "FAIL",
                    "V07",
                    shot_label,
                    f"【核心人物】命中多人打包泛称“{m_vague.group(0)}”（易致克隆人；2–4人须逐人给四维错位短卡，≥5人远景须标精确人数+混搭错色+背侧影虚焦）。",
                )
            )
            continue

        # 2. 按三级无图防克隆锁分流校验
        if RE_DISTANT_LARGE_CROWD.search(entry):
            # L3: 远景 / >=5 人背景人群
            fine_hits = set(RE_FINE_FACIAL_DETAIL.findall(entry))
            if len(fine_hits) >= 3:
                issues.append(
                    Issue(
                        "WARN",
                        "V07",
                        shot_label,
                        f"远景/≥5人背景人群“{subject[:14]}”堆叠了 {len(fine_hits)} 项精细五官，易诱发畸变鬼脸或主角贴脸克隆，建议改用混搭错色衣着 + 背侧影自然虚焦。",
                    )
                )
            has_color_mix = len(set(RE_COLOR_WORDS.findall(entry))) >= 2 or bool(
                re.search(r"(?:混搭|错色|互异|各色|低饱和|不同衣色)", entry)
            )
            if not has_color_mix:
                issues.append(
                    Issue(
                        "FAIL",
                        "V07",
                        shot_label,
                        f"远景/多人群像“{subject[:14]}”缺少低饱和错色/混搭衣着描写，易生成整排同衣克隆人。",
                    )
                )
            if not RE_DISTANT_ORIENT_DEFOCUS.search(entry):
                issues.append(
                    Issue(
                        "WARN",
                        "V07",
                        shot_label,
                        f"远景/≥5人背景人群“{subject[:14]}”建议注明“背影/侧影/浅景深自然虚焦”，避免远景露脸引发换脸克隆。",
                    )
                )
        elif RE_SMALL_GROUP_COUNT.search(entry):
            # L2: 2–4 人前中景小群像
            if not RE_PER_PERSON_BREAKDOWN.search(entry):
                issues.append(
                    Issue(
                        "FAIL",
                        "V07",
                        shot_label,
                        f"前中景小群像“{subject[:14]}”未按站位逐人拆写四维错位短卡（年龄性别+辨识头脸+互不重色衣着+独立手头活），打包描写极易出现克隆人。",
                    )
                )
            elif RE_UNIFORM_HINT.search(entry):
                if len(set(RE_UNIFORM_DIFF_CUES.findall(entry))) < 2:
                    issues.append(
                        Issue(
                            "FAIL",
                            "V07",
                            shot_label,
                            f"统一制服多人组“{subject[:14]}”缺少年龄体型/发型胡须/敞怀卷袖等差异化锚点，易生成同脸克隆人。",
                        )
                    )
            else:
                missing_l2 = []
                if not RE_FACE_HEAD_CUES.search(entry):
                    missing_l2.append("逐人辨识头脸/年龄特征")
                if not RE_CLOTHING_CUES.search(entry):
                    missing_l2.append("互不重色服饰色块")
                if missing_l2:
                    issues.append(
                        Issue(
                            "FAIL",
                            "V07",
                            shot_label,
                            f"前中景小群像“{subject[:14]}”缺少【{' + '.join(missing_l2)}】描写，易出现克隆人。",
                        )
                    )
        else:
            # L1: 1–2 名无图单人对手戏路人/配角
            if "路人" in subject:
                has_solo_passerby = True
            missing_l1 = []
            if not RE_FACE_HEAD_CUES.search(entry):
                missing_l1.append("年龄/差异化五官或发型")
            if not RE_CLOTHING_CUES.search(entry):
                missing_l1.append("与主角高反差服饰色块/材质")
            if missing_l1:
                issues.append(
                    Issue(
                        "FAIL",
                        "V07",
                        shot_label,
                        f"无图单人路人/配角“{subject[:14]}”缺少【{' + '.join(missing_l1)}】描写（双人戏/近景无图人物必须补全外貌服饰，防主角参考图溢出撞脸或跨镜变脸）。",
                    )
                )

    # 3. 镜行泛称与裸称谓回指提醒
    m_tl_vague = RE_VAGUE_CROWD.search(timeline_no_quotes)
    if m_tl_vague:
        issues.append(
            Issue(
                "WARN",
                "V07",
                shot_label,
                f"【时间轴分镜】出现泛称“{m_tl_vague.group(0)}”，建议改用具体站位或服饰短标签逐一指代，降低多人克隆风险。",
            )
        )

    if has_solo_passerby:
        bare_hits = list(RE_PASSERBY_BARE.finditer(timeline_no_quotes))
        if len(bare_hits) >= 2:
            tagged = False
            for m in bare_hits:
                window = timeline_no_quotes[max(0, m.start() - 12) : m.end() + 12]
                if RE_CLOTHING_CUES.search(window) or RE_FACE_HEAD_CUES.search(window):
                    tagged = True
                    break
            if not tagged:
                issues.append(
                    Issue(
                        "WARN",
                        "V07",
                        shot_label,
                        "【时间轴分镜】多次仅写裸词“路人”，建议在切镜回指时带上 3–6 字视觉短标签（如“土黄外套圆脸大叔”），防止跨镜变脸换衣。",
                    )
                )


def validate_video_stage(
    shots: List[ShotRecord],
    model: str,
    max_duration: int,
) -> List[Issue]:
    issues: List[Issue] = []
    min_dur = 4 if model in ("2.5", "2.6") else 3

    for shot in shots:
        vp = shot.video_prompt.strip()
        if not vp:
            issues.append(
                Issue("FAIL", "V01", shot.label, "videoPrompt 为空。")
            )
            continue

        # 时长窗口核查
        if shot.duration is not None:
            if shot.duration < min_dur or shot.duration > max_duration:
                issues.append(
                    Issue(
                        "FAIL",
                        "V02",
                        shot.label,
                        f"duration ({shot.duration:g}s) 超出 Seedance {model} 允许范围 [{min_dur}s, {max_duration}s]。",
                    )
                )

        # V01: 六段核心栏位完整性与顺序
        sections, order_found = split_six_sections(vp)
        core_found = [h for h in order_found if h in SIX_SECTIONS]
        missing = [h for h in SIX_SECTIONS if h not in sections]
        if missing:
            issues.append(
                Issue(
                    "FAIL",
                    "V01",
                    shot.label,
                    f"缺少原生六段必填栏位：{', '.join(missing)}（文武必须统一走原生六段结构）。",
                )
            )
            continue

        if core_found != SIX_SECTIONS:
            issues.append(
                Issue(
                    "FAIL",
                    "V01",
                    shot.label,
                    f"原生六段栏位顺序错误：当前为 {' -> '.join(core_found)}，标准顺序必须为 {' -> '.join(SIX_SECTIONS)}。",
                )
            )

        scene_sec = sections["【场景资产】"]
        char_sec = sections["【核心人物】"]
        stand_sec = sections["【站位声明】"]
        timeline_sec = sections["【时间轴分镜】"]
        sfx_sec = sections["【音效】"]
        ban_sec = sections["【强制禁止项】"]

        if "光" not in scene_sec and "时段" not in scene_sec:
            issues.append(
                Issue(
                    "FAIL",
                    "V01",
                    shot.label,
                    "【场景资产】缺少 `时段光影` 单一物理光源基准声明（§5.0.5b）。",
                )
            )

        head_chars = len(scene_sec) + len(char_sec) + len(stand_sec)
        if head_chars > 950 or len(vp) > 3100:
            issues.append(
                Issue(
                    "WARN",
                    "V01-BLOAT",
                    shot.label,
                    f"单段提示词偏胖（头部三栏 {head_chars} 字、全段 {len(vp)} 字；有参考图角色请省略外貌衣着复述、精简站位与静态设定，把注意力还给分镜硬动词）。",
                )
            )

        m_lazy_stand = RE_LAZY_WORDS.search(stand_sec)
        if m_lazy_stand:
            issues.append(
                Issue(
                    "FAIL",
                    "V01",
                    shot.label,
                    f"【站位声明】含跨段偷懒省略词“{m_lazy_stand.group(0)}”（模型看不见上一段提示词，必须按 C17i 全量写出固定空间锚点与交接姿态）。",
                )
            )

        m_residue = RE_CROSS_SHOT_RESIDUE.search(timeline_sec)
        if m_residue:
            issues.append(
                Issue(
                    "FAIL",
                    "V01",
                    shot.label,
                    f"【时间轴分镜】含画外跨镜残留旁述“{m_residue.group(0)}”（极易多召出人物分身，请删净画外人持续态旁述）。",
                )
            )

        # V02: Seedance 2.0 vs 2.5 语法分流核验
        if model == "2.0":
            m_hs = RE_20_FORBIDDEN_HITSTOP.search(vp)
            if m_hs:
                issues.append(
                    Issue(
                        "FAIL",
                        "V02",
                        shot.label,
                        f"Seedance 2.0 严禁使用 Hit-Stop 顿挫词“{m_hs.group(0)}”（2.0 会误判为卡帧掉帧，请改写接触回震形变与介质飞溅）。",
                    )
                )
            if RE_SOUND_ANGLE_TAG.search(sfx_sec) or "<" in sfx_sec:
                issues.append(
                    Issue(
                        "FAIL",
                        "V02",
                        shot.label,
                        "Seedance 2.0 的【音效】栏严禁使用 `<>` 尖括号时间戳语法（请改用简明自然语言列举现场实声）。",
                    )
                )
            m_fl = RE_20_FORBIDDEN_FIRSTLAST.search(vp)
            if m_fl:
                issues.append(
                    Issue(
                        "FAIL",
                        "V02",
                        shot.label,
                        f"Seedance 2.0 严禁出现首尾帧控制指令“{m_fl.group(0)}”。",
                    )
                )
        else:  # 2.5 / 2.6
            if sfx_sec and not RE_SOUND_ANGLE_TAG.search(sfx_sec):
                issues.append(
                    Issue(
                        "WARN",
                        "V02",
                        shot.label,
                        f"Seedance {model} 的【音效】栏建议使用官方单时刻事件链 `<声源事件（2.1s）> → ...`。",
                    )
                )

        if re.search(r"\bmodel\s*=\s*seedance", vp, re.IGNORECASE):
            issues.append(
                Issue(
                    "WARN",
                    "V02",
                    shot.label,
                    "检测到尾部 `model=seedance-...` 参数串；小熊AI 宿主直连模式下应省去该元参数尾缀。",
                )
            )

        # V03: 时间轴分镜闭合 + S03~S06 文武雷达
        pre_ban_text = "\n".join(
            [
                sections.get(OPTIONAL_HEADER, ""),
                scene_sec,
                char_sec,
                stand_sec,
                timeline_sec,
                sfx_sec,
            ]
        )
        check_subshots_and_radars(
            shot_label=shot.label,
            full_text=pre_ban_text,
            timeline_text=timeline_sec,
            expected_duration=shot.duration,
            required_assets=shot.required_assets,
            issues=issues,
        )

        # V04: 对白三要素语气位与 scriptContent 发声对齐
        for m_dl in RE_DIALOGUE_LINE_IN_PROMPT.finditer(timeline_sec):
            val = m_dl.group(1).strip()
            if re.match(r"^无[。.\s]*$", val):
                continue
            val_no_quotes = RE_QUOTED_TEXT.sub("", val)
            if "【" in val_no_quotes or "】" in val_no_quotes:
                issues.append(
                    Issue(
                        "FAIL",
                        "V04",
                        shot.label,
                        f"画内台词严禁用外层【】包裹（Seedance 会将【】识别为画面字幕），请改写为 `台词：角色名（情绪·力度语速·重读XX）：\"原文\"`：{val[:42]}",
                    )
                )
            elif not RE_DIALOGUE_STRUCTURED.search(val):
                issues.append(
                    Issue(
                        "FAIL",
                        "V04",
                        shot.label,
                        f"画内台词未采用三要素语气结构 `台词：角色名（情绪·力度语速·重读XX）：\"原文\"`：{val[:42]}",
                    )
                )

        if shot.script_content:
            vocal_segs, action_segs, _ = extract_script_vocal_and_action(
                shot.script_content
            )
            prompt_compact = re.sub(r"\s+", "", timeline_sec)
            for v_seg in vocal_segs:
                # 按主要标点拆子句核验，防轻微标点差异漏检同时抓漏词
                clauses = [
                    c
                    for c in re.split(r"[，。！？；…—,.!?;]+", v_seg)
                    if len(RE_VOCAL_CHAR.findall(c)) >= 2
                ]
                for cl in clauses:
                    cl_norm = re.sub(r"\s+", "", cl)
                    if cl_norm not in prompt_compact:
                        issues.append(
                            Issue(
                                "FAIL",
                                "V04",
                                shot.label,
                                f"源剧本台词子句“{cl}”未在【时间轴分镜】中逐字还原（严禁漏词或改词）。",
                            )
                        )
            quoted_spoken = " ".join(
                m.group(3) for m in RE_DIALOGUE_STRUCTURED.finditer(timeline_sec)
            )
            for act in action_segs:
                act_no_q = RE_QUOTED_TEXT.sub("", act).strip("，。！？；：,. ")
                if len(act_no_q) >= 6 and act_no_q in quoted_spoken:
                    issues.append(
                        Issue(
                            "FAIL",
                            "V04",
                            shot.label,
                            f"严禁把 △ 动作/心理行“{act_no_q[:18]}...”放进画内【台词】朗读！",
                        )
                    )

        # V05: 前五段导演正文 C19a 零否定词根 + 平台高危词 + 【强制禁止项】极简 4 项防粉色大象
        director_pre_ban = RE_QUOTED_TEXT.sub('""', pre_ban_text)
        m_neg = RE_C19A_NEGATION.search(director_pre_ban)
        if m_neg:
            issues.append(
                Issue(
                    "FAIL",
                    "V05",
                    shot.label,
                    f"【强制禁止项】之前的导演描述出现否定词“{m_neg.group(0)}”（C19a 粉色大象效应，请改写正向可见物理状态）。",
                )
            )

        m_risk = RE_PLATFORM_HIGH_RISK.search(director_pre_ban)
        if m_risk:
            issues.append(
                Issue(
                    "FAIL",
                    "V05-SAFETY",
                    shot.label,
                    f"正文出现平台高危敏感词“{m_risk.group(0)}”（如“双手裸露”请改写为“空手”等合规表达）。",
                )
            )

        m_pink = RE_BAN_PINK_ELEPHANT.search(ban_sec)
        if m_pink:
            issues.append(
                Issue(
                    "FAIL",
                    "V05-BAN",
                    shot.label,
                    f"【强制禁止项】混入粉色大象词根“{m_pink.group(0)}”（会反向诱发穿帮并稀释禁字幕/禁BGM；请锁死极简 4 项：画面：禁字幕、禁水印（含 Logo）；音频：禁背景音乐、禁旁白。）。",
                )
            )

        if len(ban_sec) > 120:
            issues.append(
                Issue(
                    "FAIL",
                    "V05",
                    shot.label,
                    f"【强制禁止项】长达 {len(ban_sec)} 字（须保持极简 4 项基线，过长会稀释正向注意力并触发反召唤）。",
                )
            )

        declared_assets, late_formed_props = extract_declared_assets_from_scene(
            scene_sec
        )
        all_check_names = set(declared_assets) | set(shot.required_assets)
        for a_name in sorted(all_check_names):
            clean_name = re.sub(r"^(?:PRP-|CHR-|SCN-)", "", a_name).strip()
            if len(clean_name) >= 2 and clean_name in ban_sec:
                issues.append(
                    Issue(
                        "FAIL",
                        "V05",
                        shot.label,
                        f"【强制禁止项】包含本段剧情资产词根“{clean_name}”（粉色大象反召唤死律：严禁在禁止项提及当前剧情道具/角色名）！",
                    )
                )

        # V06: 后段成形道具延迟单次引用防倒灌锁
        if late_formed_props:
            subshots = parse_subshots(timeline_sec)
            for prop_name in late_formed_props:
                total_cites = count_asset_citations(timeline_sec, prop_name)
                if total_cites > 1:
                    issues.append(
                        Issue(
                            "FAIL",
                            "V06",
                            shot.label,
                            f"后段成形道具“{prop_name}”在【时间轴分镜】中被引用了 {total_cites} 次（防成品参考图倒灌死律：前中段加工镜必须 0 次引用，仅末段成型亮相镜单次引用 1 次）！",
                        )
                    )
                elif total_cites == 0:
                    issues.append(
                        Issue(
                            "WARN",
                            "V06",
                            shot.label,
                            f"后段成形道具“{prop_name}”在末段成型亮相镜未挂载占位符，建议在最后成型镜引用 1 次锁定最终外观。",
                        )
                    )
                for ss in subshots:
                    c_here = count_asset_citations(ss.body, prop_name)
                    if c_here > 0 and (
                        ss.index == 1
                        or RE_CRAFT_DEFORM_VERBS.search(ss.body)
                        or "原坯" in ss.body
                        or "原材" in ss.body
                    ):
                        issues.append(
                            Issue(
                                "FAIL",
                                "V06",
                                shot.label,
                                f"后段成形道具“{prop_name}”在原坯/加工镜头（小镜{ss.index}）提前挂载了成品占位符，必致第 0 秒成品概念倒灌！",
                            )
                        )

        # V07: 无图路人锚定与多人三级防克隆锁
        check_unreferenced_characters_v07(
            shot_label=shot.label,
            char_sec=char_sec,
            timeline_sec=timeline_sec,
            issues=issues,
        )

    return issues


# ---------------------------------------------------------------------------
# CLI 主入口
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    _configure_utf8_io()
    parser = argparse.ArgumentParser(
        description="manju-adam 分镜与 Seedance 2.0/2.5/2.6 视频提示词自动校验闸门"
    )
    parser.add_argument(
        "--stage",
        choices=("storyboard", "video"),
        required=True,
        help="校验阶段: storyboard (分镜切段完自动闸门) | video (Seedance 2.0/2.5/2.6 六段提示词闸门)",
    )
    parser.add_argument(
        "input_path",
        type=Path,
        help="待校验文件路径 (.json 或 .md)",
    )
    parser.add_argument(
        "--model",
        choices=("2.6", "2.5", "2.0"),
        default="2.5",
        help="目标 Seedance 模型版本 (默认 2.5；2.6 与 2.5 共用同一语法规则)",
    )
    parser.add_argument(
        "--max-duration",
        type=int,
        default=None,
        help="单段最大允许秒数 (默认: 2.5/2.6 为 30s, 2.0 为 15s; 可按项目 targetDuration 传 12/15/24 等)",
    )
    parser.add_argument(
        "--script",
        type=Path,
        default=None,
        help="可选: 本集源剧本文本路径，用于 storyboard 阶段整集逐行零漏词比对",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="以结构化 JSON 输出报告",
    )

    args = parser.parse_args(argv)
    if not args.input_path.is_file():
        print(f"[ERROR] 找不到输入文件: {args.input_path}", file=sys.stderr)
        return 2
    if args.script is not None and not args.script.is_file():
        print(f"[ERROR] 找不到源剧本文件: {args.script}", file=sys.stderr)
        return 2

    default_max = 15 if args.model == "2.0" else 30
    max_dur = args.max_duration if args.max_duration is not None else default_max
    if args.model == "2.0" and max_dur > 15:
        max_dur = 15  # Seedance 2.0 物理硬上限 15s

    try:
        shots = load_input_shots(args.input_path, args.stage)
    except Exception as exc:
        print(f"[ERROR] 解析输入文件失败: {exc}", file=sys.stderr)
        return 2

    if not shots:
        print("[ERROR] 输入文件中未提取到任何分镜记录。", file=sys.stderr)
        return 2

    if args.stage == "storyboard":
        issues = validate_storyboard_stage(shots, args.model, max_dur, args.script)
    else:
        issues = validate_video_stage(shots, args.model, max_dur)

    fails = [i for i in issues if i.severity == "FAIL"]
    warns = [i for i in issues if i.severity == "WARN"]
    status = "BLOCKED" if fails else ("PASS_WITH_WARN" if warns else "PASS")

    if args.json:
        payload = {
            "status": status,
            "stage": args.stage,
            "model": f"Seedance {args.model}",
            "maxDuration": max_dur,
            "shotCount": len(shots),
            "failCount": len(fails),
            "warnCount": len(warns),
            "issues": [i.__dict__ for i in issues],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"=== [manju-adam Gate-{args.stage.upper()}] status={status} | "
            f"Seedance {args.model} (max={max_dur}s) | shots={len(shots)} | "
            f"FAIL={len(fails)} | WARN={len(warns)} ==="
        )
        for item in fails + warns:
            print(f"  [{item.severity}] [{item.code}] {item.shot_label}: {item.message}")
        if status != "BLOCKED":
            print("  -> 机检闸门通过（若为 storyboard 阶段，请继续完成 Gate-S2 导演终检 5 项语义微创回查后落库）。")
        else:
            print("  -> 机检闸门拦截：请仅对上述 FAIL 分镜做定点微创修复并重新执行本脚本，直至 FAIL=0。")

    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
