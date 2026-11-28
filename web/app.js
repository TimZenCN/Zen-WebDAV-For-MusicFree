"use strict";

const el = id => document.getElementById(id);
const select = el("sheets");
const dialog = el("editor");
let library = {musicSheets: [], version: null, paused: false};
let submit;
let importing = false;

async function request(path, data) {
    const options = data === undefined ? {} : {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-MusicFree-Admin": "1"},
        body: JSON.stringify(data),
    };
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "请求失败");
    return result;
}

function sheet() {
    return library.musicSheets.find(item => String(item.id) === select.value);
}

async function load() {
    const previous = select.value;
    library = await request("/api/library");
    select.replaceChildren(...library.musicSheets.map(item => new Option(item.title || "未命名歌单", item.id)));
    if (library.musicSheets.some(item => String(item.id) === previous)) select.value = previous;
    el("revision").textContent = library.version === null ? "尚无发布版本" : `版本 ${library.version}`;
    el("new-sheet").disabled = library.paused;
    el("upload-backup").disabled = library.paused || importing;
    el("download-backup").hidden = library.version === null;
    if (library.paused) el("message").textContent = "当前为回滚后的只读状态。";
    render();
}

function render() {
    const current = sheet();
    const songs = current?.musicList || [];
    const query = el("search").value.trim().toLocaleLowerCase();
    const visible = songs.filter(song => [song.title, song.artist, song.album, song.platform]
        .some(value => String(value ?? "").toLocaleLowerCase().includes(query)));
    el("count").textContent = query ? `${visible.length} / ${songs.length} 首` : `${songs.length} 首`;
    el("new-song").disabled = !current || library.paused;
    el("rename-sheet").disabled = !current || current.id === "favorite" || library.paused;
    el("empty").hidden = !!visible.length;
    el("empty").textContent = current ? "没有符合条件的歌曲。" : "请上传 MusicFree 备份，或新建一个歌单。";
    const rows = document.createDocumentFragment();
    for (const song of visible) {
        const row = rows.appendChild(document.createElement("tr"));
        for (const value of [song.title, song.artist, song.album, song.platform]) {
            row.insertCell().textContent = value ?? "";
        }
        const actions = row.insertCell();
        for (const [label, operation] of [["编辑", "edit"], ["删除", "delete"]]) {
            const button = actions.appendChild(document.createElement("button"));
            button.type = "button";
            button.className = operation === "delete" ? "danger" : "secondary";
            button.textContent = label;
            button.disabled = library.paused;
            button.addEventListener("click", () => songDialog(operation, song));
        }
    }
    el("songs").replaceChildren(rows);
}

function editor(title, entries, onSubmit, notice) {
    el("editor-title").textContent = title;
    el("dialog-error").textContent = "";
    el("fields").replaceChildren();
    if (notice) {
        el("fields").appendChild(document.createElement("p")).textContent = notice;
    }
    for (const [name, label, value, required] of entries) {
        const field = el("fields").appendChild(document.createElement("label"));
        field.textContent = label;
        const input = field.appendChild(document.createElement("input"));
        input.name = name;
        input.value = value ?? "";
        input.required = required;
        input.maxLength = 512;
    }
    submit = onSubmit;
    dialog.showModal();
}

function songDialog(operation, song) {
    const selected = String(sheet().id);
    const version = library.version;
    const fields = operation === "delete" ? [] : [
        ["title", "歌名", song?.title, true],
        ["artist", "歌手", song?.artist, false],
        ["album", "专辑", song?.album, false],
    ];
    if (operation === "add") fields.push(["platform", "来源平台名", "", true], ["id", "来源曲目 ID", "", true]);
    const title = {add: "添加歌曲", edit: "编辑歌曲", delete: "删除歌曲"}[operation];
    editor(title, fields, values => request("/api/song", {
        version, operation, sheet: selected,
        song: values,
        key: song ? songKey(song) : undefined,
    }), operation === "delete" ? `从此歌单删除「${song.title}」？旧设备再次备份也不会加回此歌曲。` : undefined);
}

function songKey(song) {
    return JSON.stringify([song.platform, String(song.id)]);
}

function sheetDialog(operation) {
    const selected = sheet();
    const version = library.version;
    editor(operation === "rename" ? "重命名歌单" : "新建歌单",
        [["title", "歌单名称", operation === "rename" ? selected.title : "", true]],
        values => request("/api/sheet", {version, operation, sheet: selected?.id, ...values}));
}

async function refresh() {
    try {
        el("message").textContent = "";
        await load();
    } catch (error) {
        el("message").textContent = error.message;
    }
}

el("cancel").onclick = () => dialog.close();
el("new-sheet").onclick = () => sheetDialog("add");
el("rename-sheet").onclick = () => sheetDialog("rename");
el("new-song").onclick = () => songDialog("add");
el("reload").onclick = refresh;
el("upload-backup").onclick = () => el("backup-file").click();
el("backup-file").onchange = async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file || importing) return;
    importing = true;
    el("upload-backup").disabled = true;
    el("message").textContent = "正在上传并合并备份…";
    try {
        const response = await fetch("/api/backup", {
            method: "POST",
            headers: {"Content-Type": "application/json", "X-MusicFree-Admin": "1"},
            body: file,
        });
        if (!response.ok) {
            const error = await response.json().catch(() => ({}));
            throw new Error(error.error || `上传失败（HTTP ${response.status}）`);
        }
        try {
            await load();
            if (!library.paused) el("message").textContent = "备份已合并，可以下载统一结果。";
        } catch {
            el("message").textContent = "备份已合并。请刷新页面查看结果。";
        }
    } catch (error) {
        el("message").textContent = error.message;
    } finally {
        importing = false;
        el("upload-backup").disabled = library.paused;
    }
};
select.onchange = render;
el("search").oninput = render;
el("editor-form").onsubmit = async event => {
    event.preventDefault();
    el("save").disabled = true;
    try {
        const values = Object.fromEntries(new FormData(event.target));
        await submit(values);
        dialog.close();
        await load();
        if (!library.paused) el("message").textContent = "已保存到统一备份。";
    } catch (error) {
        el(dialog.open ? "dialog-error" : "message").textContent = error.message;
    } finally {
        el("save").disabled = false;
    }
};
refresh();
