import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const NODE_TYPE = "AIHubImagePrompt";
const VISION_MODEL = "qwen3vl_8b_fp8_scaled.safetensors";
const ANALYSIS_TIMEOUT = 600000;
const CAPTION_INSTRUCTION = "Describe only the visible image in 2 to 4 concise English sentences for an image generation prompt. Include the subject, visible clothing and colors, pose, composition, background, lighting and illustration medium when evident. Do not invent identity, artist names, camera specifications, quality scores or unseen details. No title, preamble, markdown, tags or commentary. Output only the description. /no_think";

function imagePath(file) {
    if (typeof file !== "string" || !file || file.length > 2048) throw new Error("Abre el editor de origen y pulsa Save antes de analizar la imagen.");
    const normalized = file.replace(/\\/g, "/");
    if (/^[\/]|^[A-Za-z]:|:|[\x00-\x1f]/.test(normalized) ||
        normalized.split("/").some(part => !part || part === "." || part === "..")) {
        throw new Error("La composición guardada no tiene una ruta relativa válida.");
    }
    return normalized;
}

export function savedPaintSource(graph, id) {
    const source = graph?.getNodeById?.(Number(id));
    if (source?.comfyClass !== "PixaromaPaint" && source?.type !== "PixaromaPaint") {
        throw new Error("Selecciona uno de los editores de imagen del workflow.");
    }
    const value = source.widgets?.find(widget => widget.name === "PaintWidget")?.value;
    const serialized = typeof value === "object" && value !== null ? value.paint_json : value;
    let meta;
    try { meta = JSON.parse(typeof serialized === "string" ? serialized : "{}"); }
    catch { throw new Error("El editor no tiene un estado guardado válido. Ábrelo y pulsa Save."); }
    if (!meta || typeof meta !== "object" || Array.isArray(meta)) throw new Error("El editor no tiene una composición guardada válida.");
    return imagePath(meta.composite_path);
}

export function analysisPrompt(file, kind, model = VISION_MODEL) {
    const prompt = { image: { class_type: "LoadImage", inputs: { image: imagePath(file) } } };
    if (kind === "tags") {
        prompt.analysis = { class_type: "AIHubWDTaggerTask", inputs: {
            image: ["image", 0], general_threshold: 0.35, character_threshold: 0.85, include_characters: false, include_rating: false,
        } };
    } else if (kind === "caption") {
        prompt.analysis = { class_type: "PixaromaAIPrompt", inputs: {
            image: ["image", 0], AIPromptState: JSON.stringify({
                idea: CAPTION_INSTRUCTION, formula: "", model, clip_type: "minimax",
                max_length: 384, thinking: false, do_sample: false,
                release_model: true, mtp: false, seed: 0, use_default_template: true,
            }),
        } };
    } else throw new Error("Análisis no reconocido.");
    return prompt;
}

export function analysisText(history, promptId, kind) {
    if (!["tags", "caption"].includes(kind)) throw new Error("Análisis no reconocido.");
    const entry = history?.[promptId];
    if (!entry) return null;
    const status = entry.status || {};
    const messages = Array.isArray(status.messages) ? status.messages : [];
    const failure = messages.find(message => Array.isArray(message) && ["execution_error", "execution_interrupted"].includes(message[0]));
    if (status.status_str === "error" || failure) {
        throw new Error(failure?.[1]?.exception_message || "El análisis falló; revisa el registro de ComfyUI.");
    }
    if (!status.completed) return null;
    if (status.status_str && status.status_str !== "success") throw new Error("ComfyUI no confirmó que el análisis terminara correctamente.");
    const output = entry.outputs?.analysis;
    const caption = Array.isArray(output?.pixaroma_ai_prompt) ? output.pixaroma_ai_prompt[0] : null;
    if (kind === "caption" && caption?.generated === false) throw new Error("El modelo no generó una descripción. Revisa el modelo de visión seleccionado.");
    const text = kind === "tags" ? (Array.isArray(output?.text) ? output.text[0] : null) : caption?.text;
    if (typeof text !== "string" || !text.trim()) throw new Error("El análisis no devolvió texto utilizable.");
    return text.trim();
}

async function jsonRequest(path, options = {}) {
    const response = await api.fetchApi(path, options);
    let payload;
    let parsed = true;
    try { payload = await response.json(); } catch { payload = {}; parsed = false; }
    if (!response.ok || !parsed || !payload || typeof payload !== "object" || Array.isArray(payload)) {
        const message = payload?.error?.message || payload?.error || payload?.message;
        const fallback = response.ok ? "ComfyUI devolvió una respuesta JSON inválida." : `ComfyUI respondió ${response.status}. Revisa el modelo y la imagen.`;
        const error = new Error(typeof message === "string" ? message : fallback);
        error.status = response.status;
        throw error;
    }
    return payload;
}

function waitForHistory(ms, signal) {
    if (signal.aborted) return;
    return new Promise(resolve => {
        const done = () => { clearTimeout(timer); signal.removeEventListener("abort", done); resolve(); };
        const timer = setTimeout(done, ms);
        signal.addEventListener("abort", done, { once: true });
    });
}

export function applyToPrompt(node, text) {
    if (Number(node.properties?.aihub_target_prompt_node ?? 5) !== 5) throw new Error("El destino debe ser el prompt positivo 5 de este workflow.");
    const target = node.graph?.getNodeById?.(5);
    const widget = target?.widgets?.find(item => item.name === "text");
    if (!widget || (target.comfyClass !== "CLIPTextEncode" && target.type !== "CLIPTextEncode")) throw new Error("No se encontró el prompt positivo del workflow.");
    if (target.inputs?.some(input => input.name === "text" && input.link != null)) throw new Error("El prompt positivo recibe texto por un cable; revisa esa conexión primero.");
    if (typeof text !== "string" || !text.trim()) throw new Error("Primero genera o escribe un resultado.");
    node.graph.beforeChange?.();
    widget.value = text.trim();
    widget.callback?.(widget.value);
    node.graph.afterChange?.();
    node.graph.setDirtyCanvas?.(true, true);
}

function addControls(node) {
    if (node.__aihubImagePrompt) return;
    const status = document.createElement("div");
    status.style.cssText = "font:12px system-ui;padding:8px;color:#ddd;white-space:pre-wrap;overflow:auto;box-sizing:border-box;user-select:text";
    status.textContent = "Análisis opcional y local. El resultado no cambia tu prompt hasta pulsar Usar en prompt positivo.";
    const state = { busy: false, controller: null, generation: 0, removed: false, status };
    state.invalidate = () => { state.generation++; state.controller?.abort(); };
    node.__aihubImagePrompt = state;
    node.properties ||= {};
    node.properties.aihub_source_image_node ??= 4;
    node.properties.aihub_target_prompt_node ??= 5;
    node.properties.aihub_caption_model ??= VISION_MODEL;

    const sources = () => (node.graph?._nodes || []).filter(item => item.comfyClass === "PixaromaPaint" || item.type === "PixaromaPaint");
    const labels = () => sources().map(item => `${item.id} · ${item.title || "Editor de imagen"}`);
    const sourceLabel = id => sources().find(item => Number(item.id) === id)?.title || `editor ${id}`;
    const resultSourceMessage = () => {
        const source = Number(node.properties.aihub_result_source_node);
        if (!Number.isSafeInteger(source) || source <= 0 || source === Number(node.properties.aihub_source_image_node)) return "";
        return `El resultado guardado corresponde a ${sourceLabel(source)}. Selecciona esa fuente o analiza la imagen elegida.`;
    };
    const sourceWidget = node.addWidget("combo", "Imagen a analizar", "", value => {
        const selected = Number(String(value).split(" · ")[0]);
        if (!Number.isSafeInteger(selected) || !sources().some(item => Number(item.id) === selected)) {
            status.textContent = "Selecciona un editor de imagen disponible."; state.refresh(); return;
        }
        if (selected !== Number(node.properties.aihub_source_image_node)) {
            state.invalidate();
            node.graph?.beforeChange?.();
            node.properties.aihub_source_image_node = selected;
            node.graph?.afterChange?.();
            node.graph?.change?.();
            const message = resultSourceMessage();
            status.textContent = message || "Cambiaste la fuente. Puedes analizar la imagen seleccionada.";
        }
    }, { values: labels, serialize: false });
    sourceWidget.serialize = false;
    state.refresh = () => {
        const choices = labels();
        const current = choices.find(value => Number(value.split(" · ")[0]) === Number(node.properties.aihub_source_image_node));
        sourceWidget.value = current || (choices.length ? "Editor elegido no disponible" : "Sin editores de imagen");
        const message = resultSourceMessage();
        if (message) status.textContent = message;
    };
    state.refresh();

    const run = async kind => {
        if (state.busy || state.removed) return;
        state.busy = true;
        const controller = new AbortController();
        state.controller = controller;
        const signal = controller.signal;
        const generation = state.generation;
        const current = () => !state.removed && !signal.aborted && generation === state.generation;
        const timeout = setTimeout(() => {
            if (!current()) return;
            status.textContent = "Se agotó la espera. Consulta la cola antes de volver a solicitar el análisis.";
            controller.abort();
        }, ANALYSIS_TIMEOUT);
        try {
            const source = Number(node.properties.aihub_source_image_node);
            const file = savedPaintSource(node.graph, source);
            const startingText = node.widgets?.find(item => item.name === "text")?.value;
            const pendingStatus = `Analizando ${file}… Puedes seguir el trabajo en la cola.`;
            status.textContent = pendingStatus;
            const queued = await jsonRequest("/prompt", { method: "POST", headers: { "Content-Type": "application/json" }, signal,
                body: JSON.stringify({ prompt: analysisPrompt(file, kind, node.properties.aihub_caption_model), extra_data: { aihub_analysis: kind } }),
            });
            if (!current()) return;
            const id = queued.prompt_id;
            if (typeof id !== "string" || !id || (queued.node_errors && Object.keys(queued.node_errors).length)) throw new Error("ComfyUI no aceptó el análisis. Revisa el modelo y la imagen.");
            const historyPath = `/history/${encodeURIComponent(id)}`;
            let retryDelay = 1000;
            while (current()) {
                let history;
                try {
                    history = await jsonRequest(historyPath, { signal });
                } catch (error) {
                    if (!current()) return;
                    const httpStatus = error?.status;
                    const retryable = httpStatus === undefined || [408, 429].includes(httpStatus) || (httpStatus >= 500 && httpStatus < 600);
                    if (!retryable) throw new Error(`${error.message} Consulta la cola para confirmar el resultado.`);
                    status.textContent = "Conexión interrumpida. Reintentando consultar el mismo análisis.";
                    await waitForHistory(retryDelay, signal);
                    retryDelay = Math.min(retryDelay * 2, 8000);
                    continue;
                }
                if (!current()) return;
                if (retryDelay !== 1000) status.textContent = pendingStatus;
                retryDelay = 1000;
                const result = analysisText(history, id, kind);
                if (result !== null) {
                    const widget = node.widgets?.find(item => item.name === "text");
                    if (!widget) throw new Error("No se encontró el campo de resultado.");
                    if (widget.value !== startingText) {
                        status.textContent = `Tu edición se conservó. Resultado de ${sourceLabel(source)}:\n\n${result}`;
                        return;
                    }
                    node.graph?.beforeChange?.();
                    node.properties.aihub_result_source_node = source;
                    widget.value = result;
                    widget.callback?.(result);
                    node.graph?.afterChange?.();
                    node.graph?.setDirtyCanvas?.(true, true);
                    status.textContent = `Listo. Resultado de ${sourceLabel(source)}. Revisa el texto antes de copiarlo al prompt positivo.`;
                    return;
                }
                await waitForHistory(650, signal);
            }
        } catch (error) {
            if (current()) status.textContent = `No se completó: ${error.message}`;
        } finally {
            clearTimeout(timeout);
            if (state.controller === controller) { state.busy = false; state.controller = null; }
        }
    };
    for (const [name, callback] of [
        ["Describir imagen (LLM)", () => run("caption")],
        ["Obtener etiquetas (WD)", () => run("tags")],
        ["Usar en prompt positivo", () => {
            try {
                const message = resultSourceMessage();
                if (message) throw new Error(message);
                applyToPrompt(node, node.widgets?.find(widget => widget.name === "text")?.value);
                status.textContent = "Prompt positivo actualizado. Puedes ajustar el texto y usarlo en cualquier ruta de generación.";
            } catch (error) { status.textContent = error.message; }
        }],
    ]) {
        const widget = node.addWidget("button", name, null, callback, { serialize: false });
        widget.serialize = false;
    }
    const statusWidget = node.addDOMWidget("analysis_status", "custom", status, { serialize: false, getMinHeight: () => 65 });
    statusWidget.serialize = false;
    const removed = node.onRemoved;
    node.onRemoved = function(...args) { state.removed = true; state.invalidate(); return removed?.apply(this, args); };
}

// The extension may attach after the constructor or after a saved node size loads.
function ensureControls(node) {
    if (node?.comfyClass !== NODE_TYPE && node?.type !== NODE_TYPE) return;
    addControls(node);
    node.__aihubImagePrompt?.refresh();
    const required = node.computeSize?.();
    if (required && node.setSize) {
        const size = [Math.max(node.size?.[0] || 0, required[0]), Math.max(node.size?.[1] || 0, required[1])];
        if (size[0] !== node.size?.[0] || size[1] !== node.size?.[1]) node.setSize(size);
    }
}
app.registerExtension({
    name: "AIHub.ImagePrompt",
    async beforeRegisterNodeDef(nodeType, nodeData) {
        if (nodeData.name !== NODE_TYPE) return;
        const created = nodeType.prototype.onNodeCreated;
        nodeType.prototype.onNodeCreated = function(...args) {
            const result = created?.apply(this, args); addControls(this); return result;
        };
        const configured = nodeType.prototype.onConfigure;
        nodeType.prototype.onConfigure = function(...args) {
            const result = configured?.apply(this, args);
            this.__aihubImagePrompt?.invalidate(); this.__aihubImagePrompt?.refresh();
            return result;
        };
    },
    nodeCreated(node) {
        ensureControls(node);
    },
    loadedGraphNode(node) {
        ensureControls(node);
    },
    afterConfigureGraph() {
        for (const node of app.graph?._nodes || []) ensureControls(node);
    },
});
