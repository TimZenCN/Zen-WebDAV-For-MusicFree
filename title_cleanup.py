import re
import unicodedata

from merge import edit_song


MEDIA_SUFFIX = re.compile(r"\.(?:mp3|flac|wav|m4a|aac|ogg|opus|wma|alac|aiff|mp4|webm)$", re.I)
TRACK_NUMBER = re.compile(r"^(?:track\s*\d{1,3}\s*[-.:：、]?\s+|\d{1,3}[.、)]\s+)", re.I)
ARTIST_SEPARATOR = re.compile(r"\s+[-–—]\s+|\s*[:：–—]\s*")
TITLE_MARKS = re.compile(r"《([^《》]+)》|〈([^〈〉]+)〉")
SONG_LABEL = re.compile(
    r"(?:主题曲|片头曲|片尾曲|插曲|曲名|歌名|(?<![a-z])(?:OST|OP|ED))\s*[:：\-–—]?\s*$",
    re.I,
)
BRACKETS = (("(", ")"), ("[", "]"), ("（", "）"), ("【", "】"), ("［", "］"))
MEDIA_TAGS = {
    "official audio", "official video", "official music video", "official mv", "lyric video",
    "official lyric video", "官方mv", "官方版mv", "官方音乐视频", "官方音频",
    "4k", "8k", "1080p", "720p", "hi-res", "hi res", "flac", "mp3", "无损音质",
}


def comparison_key(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def strip_tags(title):
    while title:
        for left, right in BRACKETS:
            if title.startswith(left):
                end = title.find(right, len(left))
                if end >= 0 and comparison_key(title[len(left):end]) in MEDIA_TAGS:
                    title = title[end + len(right):].strip()
                    break
            if title.endswith(right):
                start = title.rfind(left)
                if start >= 0 and comparison_key(title[start + len(left):-len(right)]) in MEDIA_TAGS:
                    title = title[:start].strip()
                    break
        else:
            return title
    return title


def strip_media_labels(title, reasons):
    stripped = strip_tags(title)
    if stripped != title and "移除视频或音质标签" not in reasons:
        reasons.append("移除视频或音质标签")
    title, suffix_removed = MEDIA_SUFFIX.subn("", stripped)
    if not suffix_removed:
        return title
    if "移除文件扩展名" not in reasons:
        reasons.append("移除文件扩展名")
    title, numbered = TRACK_NUMBER.subn("", title.rstrip(), count=1)
    if numbered and "移除文件序号" not in reasons:
        reasons.append("移除文件序号")
    stripped = strip_tags(title)
    if stripped != title and "移除视频或音质标签" not in reasons:
        reasons.append("移除视频或音质标签")
    return stripped


def marked_title(title):
    matches = list(TITLE_MARKS.finditer(title))
    unmarked = TITLE_MARKS.sub("", title)
    if any(mark in unmarked for mark in "《》〈〉"):
        return None
    if len(matches) > 1:
        matches = [match for match in matches if SONG_LABEL.search(title[:match.start()])]
    if len(matches) != 1:
        return None
    match = matches[0]
    return (match.group(1) or match.group(2)).strip() or None


def suggestion(song):
    original = song["title"]
    title = " ".join(original.strip("\ufeff").split())
    quoted = marked_title(title)
    if quoted and len(quoted) <= 512:
        return quoted, ["优先提取书名号内的歌名"]
    reasons = ["整理空白"] if title != original else []
    title = strip_media_labels(title, reasons)
    artist = song.get("artist")
    if isinstance(artist, str) and artist.strip():
        artist_key = comparison_key(artist)
        for separator in ARTIST_SEPARATOR.finditer(title):
            if comparison_key(title[:separator.start()]) == artist_key:
                title = title[separator.end():].strip()
                reasons.append("移除与歌手字段匹配的前缀")
                title = strip_media_labels(title, reasons)
                break
    if title and title != original and len(title) <= 512:
        return title, reasons
    return None


def candidates(state):
    records = []
    for sheet_id, entry in state["sheets"].items():
        title = entry["meta"]["title"]
        for key, song in entry["songs"].items():
            result = suggestion(song)
            if result is None:
                continue
            proposed, reasons = result
            records.append({
                "sheet": sheet_id, "playlist": title, "key": key, "original": song["title"],
                "artist": song.get("artist"), "platform": song["platform"],
                "suggestion": proposed, "reasons": reasons,
            })
    return records


def apply_review(state, items):
    if not isinstance(items, list) or not items:
        raise ValueError("请先勾选要通过的建议")
    seen = set()
    count = 0
    for item in items:
        if not isinstance(item, dict) or not all(
            isinstance(item.get(field), str) for field in ("sheet", "key", "original", "title")
        ):
            raise ValueError("清洗记录格式无效")
        sheet, key = item["sheet"], item["key"]
        if (sheet, key) in seen:
            raise ValueError("清洗记录包含重复歌曲")
        seen.add((sheet, key))
        entry = state["sheets"].get(sheet)
        song = entry["songs"].get(key) if entry else None
        if not song or song["title"] != item["original"] or suggestion(song) is None:
            raise ValueError("清洗建议已变化，请刷新后再确认")
        title = item["title"].strip()
        if not title or len(title) > 512 or any(ord(char) < 32 for char in title):
            raise ValueError("歌名须为 1 至 512 个字符，且不能包含控制字符")
        if title == song["title"]:
            continue
        edit_song(state, "edit", {"sheet": sheet, "key": key, "song": {"title": title}})
        count += 1
    return count
