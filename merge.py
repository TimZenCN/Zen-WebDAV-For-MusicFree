import copy
import json


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def song_key(song):
    return json.dumps([song["platform"], str(song["id"])], ensure_ascii=False, separators=(",", ":"))


def identifier(value):
    return (isinstance(value, str) and bool(value.strip())) or type(value) is int


def validate_song(song):
    if (not isinstance(song, dict) or not identifier(song.get("id"))
            or not isinstance(song.get("platform"), str) or not song["platform"].strip()
            or not isinstance(song.get("title"), str)):
        raise ValueError("每首歌须有有效的 id、platform 和 title")


def unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("JSON 含有重复字段")
        value[key] = item
    return value


def parse_backup(raw):
    backup = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    if not isinstance(backup, dict):
        raise ValueError("备份须为 JSON 对象")
    version = backup.get("version", 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError("备份版本不受支持")
    if version == 2:
        if backup.get("format") != "musicfree-backup":
            raise ValueError("无法识别 v2 备份的格式标记")
        sections = backup.get("sections")
        if not isinstance(sections, dict) or not isinstance(sections.get("musicSheets"), list):
            raise ValueError("v2 备份须包含 sections.musicSheets 数组")
        sheets = sections["musicSheets"]
    else:
        sheets = backup.get("musicSheets")
        if not isinstance(sheets, list):
            raise ValueError("备份须包含 musicSheets 数组")
    seen = set()
    for sheet in sheets:
        if (not isinstance(sheet, dict) or not identifier(sheet.get("id"))
                or not isinstance(sheet.get("title"), str)
                or not isinstance(sheet.get("musicList"), list)):
            raise ValueError("歌单须包含有效的 id、title 和 musicList")
        key = str(sheet["id"])
        if key in seen:
            raise ValueError("备份含重复歌单 ID")
        seen.add(key)
        for song in sheet["musicList"]:
            validate_song(song)
    encode(backup)
    return sheets


def initial_state():
    return {"sheets": {}, "aliases": {}, "sequence": 0}


def merge(state, incoming):
    sheets = state["sheets"]
    matches = {}
    reserved = set()
    conflicts = []
    for sheet in incoming:
        source_id = str(sheet["id"])
        target = state["aliases"].get(source_id)
        if target is not None:
            matches[source_id] = target
            reserved.add(target)
    for sheet in incoming:
        source_id, title = str(sheet["id"]), sheet["title"]
        if source_id not in matches:
            titles = [key for key, entry in sheets.items()
                      if key != "favorite" and title in entry["names"]]
            unique_incoming = sum(item["title"] == title for item in incoming) == 1
            if source_id != "favorite" and title and unique_incoming and len(titles) == 1 and titles[0] not in reserved:
                target = titles[0]
            else:
                target = source_id
                if titles or not unique_incoming:
                    conflicts.append({"kind": "ambiguous_title", "id": source_id, "title": title})
                if target != "favorite":
                    while target in sheets:
                        state["sequence"] += 1
                        target = f'webdav-{state["sequence"]}'
                meta = {k: v for k, v in sheet.items() if k != "musicList"}
                output_title = title
                suffix = 2
                used = {entry["meta"]["title"] for entry in sheets.values()}
                if source_id == "favorite" and title in used:
                    for entry in sheets.values():
                        if entry["meta"]["title"] == title:
                            while f"{title} ({suffix})" in used:
                                suffix += 1
                            entry["meta"]["title"] = f"{title} ({suffix})"
                            entry["names"].append(entry["meta"]["title"])
                            used.add(entry["meta"]["title"])
                else:
                    while output_title in used:
                        output_title = f"{title} ({suffix})"
                        suffix += 1
                meta.update(id=target, title=output_title)
                sheets[target] = {"meta": meta, "names": list(dict.fromkeys([title, output_title])),
                                  "songs": {}, "removed": [], "edited": {}}
                state["aliases"][target] = target
            state["aliases"][source_id] = target
            reserved.add(target)
        else:
            target = matches[source_id]

        entry = sheets[target]
        if title not in entry["names"] and title != entry["meta"]["title"]:
            entry["names"].append(title)
            conflicts.append({"kind": "alternate_title", "id": target, "title": title})
        removed = set(entry["removed"])
        for song in sheet["musicList"]:
            key = song_key(song)
            if key in removed:
                continue
            if key not in entry["songs"]:
                entry["songs"][key] = song
                continue
            existing = entry["songs"][key]
            edited = entry.get("edited", {}).get(key, [])
            for field, value in song.items():
                if field not in ("id", "platform") and field not in edited and existing.get(field) in (None, "", [], {}):
                    if value not in (None, "", [], {}):
                        existing[field] = value
    return conflicts


def export(state):
    sheets = []
    for entry in state["sheets"].values():
        songs = list(entry["songs"].values())
        sheets.append({**entry["meta"], "worksNum": len(songs), "musicList": songs})
    return {"musicSheets": sheets}


def edit_song(state, operation, data):
    entry = state["sheets"].get(data.get("sheet"))
    if entry is None:
        raise ValueError("歌单不存在")
    songs = entry["songs"]
    if operation == "add":
        song = data.get("song")
        validate_song(song)
        if not song["title"].strip():
            raise ValueError("请填写歌曲标题")
        key = song_key(song)
        if key in songs:
            raise ValueError("这个歌单已有该歌曲")
        song = copy.deepcopy(song)
        if key in entry["removed"]:
            entry["removed"].remove(key)
        songs[key] = song
        return
    key = data.get("key")
    if key not in songs:
        raise ValueError("歌曲不存在，可能已被其他操作修改")
    if operation == "delete":
        del songs[key]
        entry.get("edited", {}).pop(key, None)
        entry["removed"].append(key)
        return
    if operation != "edit":
        raise ValueError("未知操作")
    changes = data.get("song")
    if not isinstance(changes, dict):
        raise ValueError("缺少歌曲内容")
    for field in ("title", "artist", "album"):
        if field in changes:
            if not isinstance(changes[field], str) or (field == "title" and not changes[field].strip()):
                raise ValueError("请填写有效的歌曲标题")
            songs[key][field] = changes[field]
            edited = entry.setdefault("edited", {}).setdefault(key, [])
            if field not in edited:
                edited.append(field)
