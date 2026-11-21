import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { openVaultPicker } from "./vault_picker.js";

// stack_data is the serialized source of truth; cards are only its editor.
const NODE_TYPE = "AIHubVaultLoraStack";
const MAX_ROWS = 32;
const MAX_JSON = 262144;
const MIN_WIDTH = 470;
const LORA_TYPES = new Set(["lora", "locon", "lycoris", "lokr"]);

function finiteWeight(value, fallback = 1) {
    if (value === undefined || value === null) return fallback;
    if (typeof value !== "number" || !Number.isFinite(value) || Math.abs(value) > 20) {
        throw new Error("Los pesos deben ser números entre -20 y 20.");
    }
    return value;
}

export function normalizeStack(raw) {
    if (typeof raw === "string" && raw.length > MAX_JSON) throw new Error("La lista de LoRAs es demasiado grande.");
    const parsed = typeof raw === "string" ? JSON.parse(raw || '{"version":1,"loras":[]}') : raw;
    if (!Array.isArray(parsed) && (!parsed || parsed.version !== 1 || !Array.isArray(parsed.loras))) {
        throw new Error("Formato de lista de LoRAs no compatible.");
    }
    const source = Array.isArray(parsed) ? parsed : parsed.loras;
    if (source.length > MAX_ROWS) throw new Error("El máximo es de 32 LoRAs por nodo.");
    return source.map((item) => {
        if (!item || typeof item !== "object" || Array.isArray(item)) throw new Error("Fila LoRA inválida.");
        const hash = item.hash ?? "";
        if (typeof hash !== "string" || (hash && !/^[a-fA-F0-9]{64}$/.test(hash))) throw new Error("Identidad LoRA inválida.");
        const file = item.backend_file === undefined ? "" : item.backend_file;
        if (typeof file !== "string" || (!file && !hash) ||
            (file && (/(^[\\/]|^[A-Za-z]:|:|\0)/.test(file) ||
                file.replace(/\\/g, "/").split("/").some((part) => part === ".." || part === ".")))) {
            throw new Error("El LoRA necesita un hash válido o un nombre relativo del catálogo de ComfyUI.");
        }
        if (item.enabled !== undefined && typeof item.enabled !== "boolean") throw new Error("El estado del LoRA debe ser verdadero o falso.");
        const row = {
            hash: hash.toLowerCase(), backend_file: file,
            name: typeof item.name === "string" && item.name ? item.name : (file.split(/[\\/]/).pop() || "LoRA " + hash.slice(0, 12)),
            enabled: item.enabled ?? true,
            strength_model: finiteWeight(item.strength_model),
        };
        if (item.strength_clip !== undefined && item.strength_clip !== null) {
            row.strength_clip = finiteWeight(item.strength_clip, row.strength_model);
        }
        for (const key of ["thumbnail_url", "base_model"]) {
            if (typeof item[key] === "string") row[key] = item[key];
        }
        if (Array.isArray(item.triggers)) row.triggers = item.triggers.filter((word) => typeof word === "string");
        else if (typeof item.triggers === "string") row.triggers = item.triggers;
        return row;
    });
}

function element(tag, text, style = {}) {
    const result = document.createElement(tag);
    if (text !== undefined) result.textContent = text;
    Object.assign(result.style, style);
    return result;
}

function safeThumbnail(url) {
    if (typeof url !== "string" || !/^\/aihub-vault\/models\/[a-fA-F0-9]{64}\/thumbnail(?:\?.*)?$/.test(url)) return "";
    return url;
}

const CONTROL_STYLE = {
    background: "var(--comfy-input-bg, #222)", color: "var(--input-text, #ddd)",
    border: "1px solid var(--border-color, #555)", borderRadius: "4px",
    font: "inherit", padding: "4px 6px", boxSizing: "border-box",
};

function button(text, title, action) {
    const control = element("button", text, { ...CONTROL_STYLE, cursor: "pointer" });
    control.type = "button";
    control.title = title;
    control.addEventListener("click", (event) => { event.preventDefault(); event.stopPropagation(); action(); });
    return control;
}

function installEditor(node) {
    if (node.__aihubVault) return;
    const stackWidget = node.widgets?.find((widget) => widget.name === "stack_data");
    if (!stackWidget) return;
    // Hide the ordinary STRING editor without removing its serialized widget.
    stackWidget.type = "converted-widget";
    stackWidget.computeSize = () => [0, -4];
    if (stackWidget.inputEl) stackWidget.inputEl.style.display = "none";
    if (stackWidget.element) stackWidget.element.style.display = "none";

    const state = node.__aihubVault = {
        rows: [], readError: null, removed: false, generation: 0, requests: new Set(), queue: Promise.resolve(),
        picker: null, pickerOpening: false, internalWriteValue: null,
    };
    const root = element("div", undefined, {
        display: "flex", flexDirection: "column", gap: "7px", width: "100%", height: "100%",
        minHeight: "0", overflow: "hidden", boxSizing: "border-box", padding: "7px",
        font: "12px var(--font, sans-serif)", color: "var(--fg-color, #ddd)",
        background: "var(--comfy-menu-bg, #292929)", borderRadius: "6px",
    });
    root.className = "aihub-vault-stack";
    const toolbar = element("div", undefined, { display: "flex", gap: "6px", alignItems: "center", flexShrink: "0" });
    const open = button("Agregar LoRA", "Seleccionar LoRAs en la interfaz de Model Vault.", () => { openPicker(); });
    const count = element("span", "", { marginLeft: "auto", color: "var(--descrip-text, #aaa)", whiteSpace: "nowrap" });
    toolbar.append(open, count);
    const list = element("div", undefined, { display: "flex", flexDirection: "column", gap: "6px", overflowY: "auto", minHeight: "0", flex: "1 1 auto" });
    const status = element("div", "", {
        minHeight: "28px", flexShrink: "0", fontSize: "11px", lineHeight: "14px",
        overflowWrap: "anywhere", color: "var(--descrip-text, #aaa)",
    });
    status.setAttribute("role", "status");
    root.append(toolbar, list, status);
    const uiWidget = node.addDOMWidget("vault_cards", "AIHubVaultCards", root, {
        serialize: false, hideOnZoom: false,
        getMinHeight: () => editorHeight(),
        getMaxHeight: () => editorHeight(),
    });
    uiWidget.options = { ...(uiWidget.options || {}), serialize: false };
    uiWidget.computeSize = () => [MIN_WIDTH, editorHeight()];
    const previousResize = node.onResize;
    node.onResize = function(size) {
        size[0] = Math.max(MIN_WIDTH, size[0]);
        size[1] = Math.max(150 + editorHeight(), size[1]);
        return previousResize?.apply(this, arguments);
    };

    function editorHeight() { return 88 + Math.min(350, Math.max(76, state.rows.length * 106)); }
    function message(text, error = false) {
        status.textContent = text;
        status.style.color = error ? "var(--error-text, #ff9494)" : "var(--descrip-text, #aaa)";
        node.setDirtyCanvas?.(true, true);
    }
    function fit() {
        requestAnimationFrame(() => {
            if (state.removed) return;
            const computed = node.computeSize?.() || [MIN_WIDTH, 150 + editorHeight()];
            node.setSize?.([Math.max(node.size?.[0] || 0, MIN_WIDTH), Math.max(computed[1], 150 + editorHeight())]);
            node.setDirtyCanvas?.(true, true);
        });
    }
    function write() {
        if (state.readError) {
            message("No se puede editar una lista que no pudo leerse. Recarga un workflow válido; stack_data se conserva.", true);
            return false;
        }
        const serialized = JSON.stringify({ version: 1, loras: state.rows });
        // Comfy DOMWidget.value calls callback, including for our own writes.
        // Keep the marker beyond this assignment to also ignore deferred echoes.
        state.internalWriteValue = serialized;
        stackWidget.value = serialized;
        node.graph?.change?.();
        node.setDirtyCanvas?.(true, true);
    }
    function render() {
        list.replaceChildren();
        count.textContent = state.rows.length + " / " + MAX_ROWS + " LoRAs";
        if (!state.rows.length) {
            const empty = element("div", state.readError ? "La lista guardada necesita corregirse antes de agregar LoRAs." : "Pulsa Agregar LoRA y elige desde las tarjetas de Model Vault.", {
                padding: "18px 12px", textAlign: "center", border: "1px dashed var(--border-color, #666)",
                borderRadius: "5px", lineHeight: "18px",
            });
            empty.title = "En Model Vault: clic derecho en la tarjeta y Agregar al stack.";
            list.append(empty);
        }
        state.rows.forEach((row, index) => renderRow(row, index));
        fit();
    }
    function update() { write(); render(); }
    function renderRow(row, index) {
        const card = element("div", undefined, {
            display: "grid", gridTemplateColumns: "52px minmax(0, 1fr)", gap: "7px",
            border: "1px solid var(--border-color, #555)", borderRadius: "5px",
            padding: "6px", boxSizing: "border-box", flexShrink: "0",
        });
        const preview = element("div", "LoRA", {
            width: "52px", height: "76px", overflow: "hidden", display: "flex", alignItems: "center",
            justifyContent: "center", borderRadius: "3px", background: "var(--comfy-input-bg, #222)", fontSize: "10px",
        });
        const url = safeThumbnail(row.thumbnail_url);
        if (url) {
            const image = element("img", undefined, { width: "100%", height: "100%", objectFit: "cover" });
            image.src = url; image.alt = row.name; image.loading = "lazy";
            image.addEventListener("error", () => { preview.replaceChildren(document.createTextNode("Sin vista")); }, { once: true });
            preview.replaceChildren(image);
        }
        const body = element("div", undefined, { display: "flex", flexDirection: "column", gap: "5px", minWidth: "0" });
        const heading = element("div", undefined, { display: "flex", gap: "5px", alignItems: "center", minWidth: "0" });
        const enabled = element("input");
        enabled.type = "checkbox"; enabled.checked = row.enabled;
        enabled.title = "Activar este LoRA. Desactivarlo conserva sus ajustes.";
        enabled.addEventListener("change", () => { row.enabled = enabled.checked; write(); card.style.opacity = row.enabled ? "1" : "0.6"; });
        const name = element("span", row.name, { overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: "1", fontWeight: "600" });
        name.title = [row.backend_file, row.base_model, row.triggers && "Activadores: " + (Array.isArray(row.triggers) ? row.triggers.join(", ") : row.triggers)].filter(Boolean).join("\n");
        const up = button("↑", "Aplicar este LoRA antes del anterior.", () => {
            if (index === 0) return;
            [state.rows[index - 1], state.rows[index]] = [state.rows[index], state.rows[index - 1]]; update();
        });
        up.disabled = index === 0;
        const down = button("↓", "Aplicar este LoRA después del siguiente.", () => {
            if (index === state.rows.length - 1) return;
            [state.rows[index + 1], state.rows[index]] = [state.rows[index], state.rows[index + 1]]; update();
        });
        down.disabled = index === state.rows.length - 1;
        const remove = button("×", "Quitar esta fila del nodo. No borra el archivo del modelo.", () => { state.rows.splice(index, 1); update(); });
        heading.append(enabled, name, up, down, remove);
        const weights = element("div", undefined, { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" });
        function weightInput(label, key, value) {
            const wrap = element("label", undefined, { display: "flex", gap: "4px", alignItems: "center" });
            wrap.append(document.createTextNode(label));
            const input = element("input", undefined, { ...CONTROL_STYLE, width: "70px", minWidth: "0" });
            input.type = "number"; input.step = "0.05"; input.min = "-20"; input.max = "20"; input.value = String(value);
            input.title = label === "Modelo" ? "Fuerza del LoRA sobre el modelo. Cero desactiva su efecto." : "Fuerza independiente sobre CLIP, si la arquitectura y el LoRA la utilizan.";
            input.addEventListener("input", () => {
                const parsed = Number(input.value);
                const valid = input.value.trim() !== "" && Number.isFinite(parsed) && Math.abs(parsed) <= 20;
                input.setCustomValidity(valid ? "" : "Introduce un número entre -20 y 20.");
                if (!valid) { message("Peso inválido; se conserva el último valor válido.", true); return; }
                row[key] = parsed; write(); message("Ajustes guardados en el nodo.");
            });
            input.addEventListener("blur", () => { input.value = String(row[key]); input.setCustomValidity(""); });
            wrap.append(input); return wrap;
        }
        weights.append(weightInput("Modelo", "strength_model", row.strength_model));
        const customClip = row.strength_clip !== undefined;
        const clipLabel = element("label", undefined, { display: "flex", gap: "3px", alignItems: "center", whiteSpace: "nowrap" });
        const clipToggle = element("input"); clipToggle.type = "checkbox"; clipToggle.checked = customClip;
        clipToggle.title = "Sin marcar, CLIP utiliza el mismo peso que Modelo. No requiere conectar CLIP.";
        clipToggle.addEventListener("change", () => {
            if (clipToggle.checked) row.strength_clip = row.strength_model;
            else delete row.strength_clip;
            update();
        });
        clipLabel.append(clipToggle, document.createTextNode("CLIP propio")); weights.append(clipLabel);
        if (customClip) weights.append(weightInput("CLIP", "strength_clip", row.strength_clip));
        const fileLabel = row.backend_file || "Identidad: " + row.hash;
        const file = element("div", fileLabel, { fontSize: "10px", opacity: "0.65", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" });
        file.title = row.backend_file || "La ruta se resolverá por este hash al ejecutar: " + row.hash;
        body.append(heading, weights, file); card.append(preview, body);
        card.style.opacity = row.enabled ? "1" : "0.6";
        list.append(card);
    }
    function restore() {
        state.internalWriteValue = null;
        state.generation++;
        state.picker?.close();
        for (const controller of state.requests) controller.abort();
        try {
            state.rows = normalizeStack(stackWidget.value);
            state.readError = null;
            render();
            message("Orden de aplicación: de arriba hacia abajo. CLIP es opcional.");
        } catch (error) {
            state.readError = error.message;
            state.rows = [];
            render();
            message("No se pudo leer stack_data: " + error.message + " El contenido original se conserva; la edición está bloqueada.", true);
        }
    }
    async function getJson(path, { signal } = {}) {
        const controller = new AbortController();
        state.requests.add(controller);
        const abortFromCaller = () => controller.abort();
        if (signal?.aborted) controller.abort();
        else signal?.addEventListener("abort", abortFromCaller, { once: true });
        const timeout = setTimeout(() => controller.abort(), 12000);
        try {
            const response = await api.fetchApi(path, { signal: controller.signal });
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || "No fue posible consultar Model Vault.");
            return data;
        } finally {
            clearTimeout(timeout); state.requests.delete(controller);
            signal?.removeEventListener("abort", abortFromCaller);
        }
    }
    function selectionAbort() {
        const error = new Error("La selección se cerró o el nodo cambió.");
        error.name = "AbortError";
        return error;
    }
    function normalizedFile(value) { return String(value || "").split(String.fromCharCode(92)).join("/").toLowerCase(); }
    function addSelection(hash, { signal, isCurrent = () => true } = {}) {
        const generation = state.generation;
        const current = () => !state.removed && generation === state.generation && !signal?.aborted && isCurrent();
        const result = state.queue.then(async () => {
            if (!current()) throw selectionAbort();
            if (state.readError) throw new Error("Recarga un workflow válido antes de agregar LoRAs; stack_data original se conserva.");
            if (state.rows.some((row) => row.hash && row.hash === hash)) {
                return { status: "exists", message: "Este LoRA ya está en la lista; sus pesos y activación se conservan." };
            }
            message("Consultando la LoRA seleccionada en Model Vault…");
            const detail = await getJson("/aihub-vault/models/" + hash, { signal });
            if (!current()) throw selectionAbort();
            if (typeof detail.hash !== "string" || detail.hash.toLowerCase() !== hash) throw new Error("Model Vault devolvió otra identidad de LoRA.");
            if (!LORA_TYPES.has(String(detail.model_type || "").toLowerCase())) throw new Error("La selección no es una LoRA compatible.");
            const row = normalizeStack({ version: 1, loras: [{ ...detail, hash, enabled: true, strength_model: 1 }] })[0];
            if (state.rows.some((existing) => existing.hash === hash ||
                (existing.backend_file && normalizedFile(existing.backend_file) === normalizedFile(row.backend_file)))) {
                return { status: "exists", message: "Este LoRA ya está en la lista; sus pesos y activación se conservan." };
            }
            if (state.rows.length >= MAX_ROWS) throw new Error("El máximo es de 32 LoRAs por nodo.");
            if (!current()) throw selectionAbort();
            state.rows.push(row);
            update();
            return { status: "added", message: "LoRA agregado. Puedes ajustar su peso en el nodo." };
        });
        state.queue = result.catch(() => {});
        return result;
    }
    async function openPicker() {
        if (state.removed || state.pickerOpening) return;
        if (state.picker && !state.picker.closed) { state.picker.focus(); return; }
        if (state.readError) { message("Recarga un workflow válido antes de agregar LoRAs; stack_data original se conserva.", true); return; }
        const generation = state.generation;
        state.pickerOpening = true;
        open.disabled = true;
        try {
            const config = await getJson("/aihub-vault/config");
            if (state.removed || generation !== state.generation) return;
            let picker;
            picker = openVaultPicker({
                vaultUrl: config.vault_url, onSelect: addSelection, onMessage: message,
                onClose() { if (state.picker === picker) state.picker = null; },
            });
            state.picker = picker;
        } catch (error) {
            if (!state.removed && generation === state.generation) message(error.name === "AbortError" ? "Se canceló la apertura de Model Vault." : error.message, true);
        } finally { state.pickerOpening = false; open.disabled = false; }
    }
    const priorConfigure = node.onConfigure;
    node.onConfigure = function() { const result = priorConfigure?.apply(this, arguments); restore(); return result; };
    const priorCallback = stackWidget.callback;
    stackWidget.callback = function() {
        const result = priorCallback?.apply(this, arguments);
        if (stackWidget.value !== state.internalWriteValue) restore();
        return result;
    };
    const priorRemoved = node.onRemoved;
    node.onRemoved = function() {
        state.removed = true; state.generation++;
        state.picker?.close();
        for (const controller of state.requests) controller.abort();
        return priorRemoved?.apply(this, arguments);
    };
    restore();
}

app.registerExtension({
    name: "AIHub.VaultLoraStack",
    beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;
        const prior = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function() {
            const result = prior?.apply(this, arguments);
            installEditor(this);
            return result;
        };
    },
});
