"use strict";

const el = id => document.getElementById(id);
const pageSize = 50;
const selected = new Set();
const drafts = new Map();
let snapshot = {items: [], version: null, paused: false};
let page = 0;
let pending = true;

function identity(item) {
    return JSON.stringify([item.sheet, item.key]);
}

function matchingItems() {
    const query = el("search").value.trim().toLocaleLowerCase();
    return snapshot.items.filter(item => [item.original, item.suggestion, item.artist, item.playlist]
        .some(value => String(value ?? "").toLocaleLowerCase().includes(query)));
}

function renderControls(total, matches) {
    el("summary").textContent = `匹配 ${matches} 条 · 共 ${total} 条建议 · 已勾选 ${selected.size} 条`;
    el("approve").disabled = pending || snapshot.paused || !selected.size;
    el("select-results").disabled = pending || snapshot.paused || !matches;
    el("clear-selection").disabled = pending || !selected.size;
    el("reload").disabled = pending;
}

function render() {
    const results = matchingItems();
    const pages = Math.ceil(results.length / pageSize);
    page = Math.min(page, Math.max(pages - 1, 0));
    el("page-number").textContent = pages ? `第 ${page + 1} / ${pages} 页` : "";
    el("previous").disabled = pending || page === 0;
    el("next").disabled = pending || page + 1 >= pages;
    el("empty").hidden = !!results.length;
    el("empty").textContent = snapshot.items.length ? "没有匹配的建议。" : "暂时没有待确认的清洗建议。";
    renderControls(snapshot.items.length, results.length);

    const rows = document.createDocumentFragment();
    for (const item of results.slice(page * pageSize, (page + 1) * pageSize)) {
        const key = identity(item);
        const row = rows.appendChild(document.createElement("tr"));
        const checkbox = row.insertCell().appendChild(document.createElement("input"));
        checkbox.type = "checkbox";
        checkbox.checked = selected.has(key);
        checkbox.disabled = pending || snapshot.paused;
        checkbox.setAttribute("aria-label", `勾选 ${item.original}`);
        checkbox.onchange = () => {
            if (checkbox.checked) selected.add(key);
            else selected.delete(key);
            renderControls(snapshot.items.length, results.length);
        };

        const original = row.insertCell();
        original.appendChild(document.createElement("span")).textContent = item.original;
        original.appendChild(document.createElement("small")).textContent =
            [item.playlist, item.artist, item.platform].filter(Boolean).join(" · ");
        const title = row.insertCell().appendChild(document.createElement("input"));
        title.value = drafts.get(key) ?? item.suggestion;
        title.maxLength = 512;
        title.disabled = pending || snapshot.paused;
        title.setAttribute("aria-label", `${item.original} 的建议歌名`);
        title.oninput = () => drafts.set(key, title.value);
        row.insertCell().textContent = item.reasons.join("、");
        const approve = row.insertCell().appendChild(document.createElement("button"));
        approve.textContent = "通过";
        approve.className = "secondary";
        approve.disabled = pending || snapshot.paused;
        approve.onclick = () => apply([item]);
    }
    el("results").replaceChildren(rows);
}

async function request(payload) {
    const options = payload ? {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-MusicFree-Admin": "1"},
        body: JSON.stringify(payload),
    } : {};
    const response = await fetch("/api/title-cleanup", options);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || "请求失败");
    return body;
}

async function load() {
    snapshot = await request();
    const available = new Set(snapshot.items.map(identity));
    for (const key of selected) {
        if (!available.has(key)) selected.delete(key);
    }
    for (const key of drafts.keys()) {
        if (!available.has(key)) drafts.delete(key);
    }
}

async function reload() {
    pending = true;
    render();
    try {
        await load();
        el("message").textContent = snapshot.paused ? "当前曲库处于只读状态。" : "";
    } catch (error) {
        el("message").textContent = error.message;
    } finally {
        pending = false;
        render();
    }
}

async function apply(items) {
    if (pending || !items.length) return;
    const updates = items.map(item => ({
        sheet: item.sheet, key: item.key, original: item.original,
        title: (drafts.get(identity(item)) ?? item.suggestion).trim(),
    }));
    if (updates.some(item => !item.title)) {
        el("message").textContent = "建议歌名不能为空。";
        return;
    }
    pending = true;
    render();
    try {
        const result = await request({version: snapshot.version, items: updates});
        for (const item of items) {
            selected.delete(identity(item));
            drafts.delete(identity(item));
        }
        el("message").textContent = `已更新 ${result.updated} 条歌名。`;
        try {
            await load();
        } catch {
            el("message").textContent += "请重新扫描以查看剩余建议。";
        }
    } catch (error) {
        el("message").textContent = error.message;
    } finally {
        pending = false;
        render();
    }
}

el("search").oninput = () => { page = 0; render(); };
el("select-results").onclick = () => {
    for (const item of matchingItems()) selected.add(identity(item));
    render();
};
el("clear-selection").onclick = () => { selected.clear(); render(); };
el("approve").onclick = () => apply(snapshot.items.filter(item => selected.has(identity(item))));
el("reload").onclick = () => {
    selected.clear();
    drafts.clear();
    reload();
};
el("previous").onclick = () => { page--; render(); };
el("next").onclick = () => { page++; render(); };
reload();
