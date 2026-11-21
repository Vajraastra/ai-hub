// Viewport-level host for the real Model Vault interface. No catalog is rebuilt here.
const VAULT_ORIGIN = "http://127.0.0.1:9753";
const SELECT_TYPE = "aihub-vault:select-lora";
const RESULT_TYPE = "aihub-vault:selection-result";
const HASH_PATTERN = /^[a-fA-F0-9]{64}$/;
const SESSION_PATTERN = /^[A-Za-z0-9_-]{16,128}$/;

export function validateVaultUrl(value) {
    let url;
    try { url = new URL(value); } catch { throw new Error("La dirección de Model Vault no es válida."); }
    if (url.origin !== VAULT_ORIGIN || url.pathname !== "/vault" || url.username || url.password || url.search || url.hash) {
        throw new Error("El selector solo puede abrir el Model Vault local en 127.0.0.1:9753/vault.");
    }
    return url;
}

export function buildPickerUrl(value, targetOrigin, sessionId) {
    const url = validateVaultUrl(value);
    const target = new URL(targetOrigin);
    if (target.origin !== targetOrigin || target.protocol !== "http:" ||
        !["127.0.0.1", "localhost", "[::1]"].includes(target.hostname) || target.username || target.password) {
        throw new Error("El selector necesita una instancia local de ComfyUI.");
    }
    if (typeof sessionId !== "string" || !SESSION_PATTERN.test(sessionId)) throw new Error("Sesión de selección inválida.");
    url.searchParams.set("picker", "loras");
    url.searchParams.set("picker_session", sessionId);
    url.searchParams.set("target_origin", targetOrigin);
    return url;
}

export function readPickerSelection(event, { origin, source, sessionId }) {
    if (!source || event?.origin !== origin || event?.source !== source) return null;
    const value = event.data;
    if (!value || typeof value !== "object" || Array.isArray(value) || value.type !== SELECT_TYPE ||
        value.sessionId !== sessionId || typeof value.hash !== "string" || !HASH_PATTERN.test(value.hash)) return null;
    return value.hash.toLowerCase();
}

export function createSelectionReceiver({ origin, source, sessionId, onSelect, sendResult, onMessage = () => {} }) {
    const controller = new AbortController();
    let active = true;
    let queue = Promise.resolve();
    function handleMessage(event) {
        if (!active) return false;
        const hash = readPickerSelection(event, { origin, source: source(), sessionId });
        if (!hash) return false;
        queue = queue.then(async () => {
            if (!active) return;
            let result;
            try {
                result = await onSelect(hash, { signal: controller.signal, isCurrent: () => active });
                if (!result || !["added", "exists"].includes(result.status)) throw new Error("No se pudo confirmar la selección.");
            } catch (error) {
                if (!active || error?.name === "AbortError") return;
                result = { status: "error", message: error?.message || "No se pudo agregar la LoRA." };
            }
            if (!active) return;
            const response = { type: RESULT_TYPE, sessionId, hash, status: result.status,
                message: typeof result.message === "string" ? result.message : "" };
            sendResult(response, origin);
            onMessage(response.message, response.status === "error");
        }).catch((error) => {
            if (active) onMessage(error?.message || "No se pudo confirmar la selección.", true);
        });
        return true;
    }
    return { handleMessage, pending: () => queue, close() { active = false; controller.abort(); } };
}

export function openVaultPicker({ vaultUrl, onSelect, onMessage = () => {}, onClose = () => {},
    windowObject = window, documentObject = document, cryptoObject = windowObject.crypto }) {
    const sessionId = cryptoObject?.randomUUID?.();
    const url = buildPickerUrl(vaultUrl, windowObject.location.origin, sessionId);
    const dialog = documentObject.createElement("dialog");
    dialog.className = "aihub-vault-picker";
    dialog.setAttribute("aria-label", "Agregar LoRAs desde Model Vault");
    Object.assign(dialog.style, {
        position: "fixed", inset: "0", width: "90vw", height: "90vh", maxWidth: "1600px", maxHeight: "90vh",
        margin: "auto", padding: "0", border: "1px solid #60636c", borderRadius: "10px",
        boxShadow: "0 20px 80px #0009", background: "#202126", color: "#eee", overflow: "hidden",
    });
    const layout = documentObject.createElement("div");
    Object.assign(layout.style, { display: "flex", flexDirection: "column", height: "100%", minHeight: "0" });
    const header = documentObject.createElement("div");
    Object.assign(header.style, { display: "flex", alignItems: "center", gap: "12px", padding: "10px 14px", flexShrink: "0", font: "14px sans-serif" });
    const title = documentObject.createElement("strong");
    title.textContent = "Model Vault";
    const hint = documentObject.createElement("span");
    hint.textContent = "Clic derecho en una LoRA → Agregar al stack";
    Object.assign(hint.style, { opacity: "0.8", flex: "1", fontSize: "12px" });
    const closeButton = documentObject.createElement("button");
    closeButton.type = "button";
    closeButton.textContent = "Cerrar";
    Object.assign(closeButton.style, { padding: "6px 12px", cursor: "pointer" });
    header.append(title, hint, closeButton);
    const status = documentObject.createElement("div");
    status.textContent = "Selecciona las LoRAs desde sus tarjetas. Puedes agregar varias sin cerrar esta ventana.";
    status.setAttribute("role", "status");
    Object.assign(status.style, { padding: "0 14px 8px", flexShrink: "0", font: "12px sans-serif", minHeight: "20px" });
    const iframe = documentObject.createElement("iframe");
    iframe.title = "Model Vault · selección de LoRAs";
    iframe.referrerPolicy = "no-referrer";
    iframe.setAttribute("sandbox", "allow-scripts allow-same-origin");
    Object.assign(iframe.style, { display: "block", border: "0", width: "100%", flex: "1 1 auto", minHeight: "0", background: "#17181d" });
    layout.append(header, status, iframe);
    dialog.append(layout);
    const previousFocus = documentObject.activeElement;
    let closed = false;
    const receiver = createSelectionReceiver({
        origin: url.origin, source: () => iframe.contentWindow, sessionId, onSelect,
        sendResult: (response, origin) => iframe.contentWindow?.postMessage(response, origin),
        onMessage(text, error) {
            status.textContent = text;
            status.style.color = error ? "#ffb1b1" : "#b9edc5";
            onMessage(text, error);
        },
    });
    const handleMessage = (event) => receiver.handleMessage(event);
    function close() {
        if (closed) return;
        closed = true;
        receiver.close();
        windowObject.removeEventListener("message", handleMessage);
        iframe.src = "about:blank";
        iframe.remove();
        if (dialog.open) dialog.close();
        dialog.remove();
        previousFocus?.focus?.();
        onClose();
    }
    closeButton.addEventListener("click", close);
    dialog.addEventListener("cancel", (event) => { event.preventDefault(); close(); });
    dialog.addEventListener("close", close);
    iframe.addEventListener("error", () => {
        if (closed) return;
        status.textContent = "No se pudo abrir Model Vault. Comprueba que AI Hub esté abierto en el puerto 9753.";
        status.style.color = "#ffb1b1";
    });
    windowObject.addEventListener("message", handleMessage);
    documentObject.body.append(dialog);
    iframe.src = url.href;
    try { dialog.showModal(); } catch (error) { close(); throw error; }
    return { close, focus: () => closeButton.focus(), get closed() { return closed; }, pending: receiver.pending };
}
