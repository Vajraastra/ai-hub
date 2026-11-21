"""LoRA loading stays native to ComfyUI; Vault supplies identity and metadata.

The saved, ordered JSON is authoritative. Existing backend_file entries execute
without the Hub. Files with a saved SHA-256 must match before loading.
No model hashing, model scans, downloads or inference happen in bridge routes.
"""
from collections import OrderedDict
from functools import lru_cache, wraps
import hashlib
import json
import math
import os
from pathlib import Path, PureWindowsPath
import re
import threading
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

HUB_ORIGIN = "http://127.0.0.1:9753"
HUB_API = HUB_ORIGIN + "/api/vault"
MAX_ROWS = 32
MAX_WEIGHT = 20.0
MAX_JSON_BYTES = 262144
MAX_HUB_BYTES = 8 * 1024 * 1024
_HASH = re.compile(r"[0-9a-fA-F]{64}\Z")
_ROUTES_REGISTERED = False


class VaultError(ValueError):
    status = 400


class MissingLoraError(VaultError):
    status = 404


class HubUnavailable(VaultError):
    status = 503


def validate_hash(value, *, optional=False):
    if optional and value in (None, ""):
        return ""
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise VaultError("El identificador de Vault debe ser un SHA256 de 64 caracteres hexadecimales.")
    return value.lower()


def _relative_name(value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        raise VaultError("backend_file debe ser el nombre relativo de una LoRA de ComfyUI.")
    value = value.replace("\\", "/")
    if (value.startswith("/") or PureWindowsPath(value).drive or ":" in value
            or any(part in ("", ".", "..") for part in value.split("/"))
            or any(ord(char) < 32 for char in value)):
        raise VaultError("backend_file no admite rutas absolutas, segmentos relativos ni caracteres de control.")
    return value


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise VaultError(f"{label} debe ser un número.")
    if not math.isfinite(value) or abs(value) > MAX_WEIGHT:
        raise VaultError(f"{label} debe ser finito y estar entre -{MAX_WEIGHT:g} y {MAX_WEIGHT:g}.")
    return float(value)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise VaultError(f"Clave JSON repetida: {key}.")
        result[key] = value
    return result


def parse_stack(stack_data):
    if not isinstance(stack_data, str) or len(stack_data.encode("utf-8")) > MAX_JSON_BYTES:
        raise VaultError("stack_data debe ser JSON de hasta 256 KiB.")
    try:
        data = json.loads(stack_data, object_pairs_hook=_unique_object)
    except (ValueError, TypeError) as exc:
        raise VaultError(f"La lista de LoRAs no contiene JSON válido: {exc}") from exc
    if isinstance(data, dict):
        if type(data.get("version")) is not int or data["version"] != 1:
            raise VaultError("Versión de stack_data no compatible; se espera version=1.")
        data = data.get("loras")
    if not isinstance(data, list) or len(data) > MAX_ROWS:
        raise VaultError(f"La lista debe contener entre 0 y {MAX_ROWS} LoRAs.")
    rows = []
    for index, item in enumerate(data, 1):
        if not isinstance(item, dict):
            raise VaultError(f"La fila {index} debe ser un objeto JSON.")
        enabled = item.get("enabled", True)
        if type(enabled) is not bool:
            raise VaultError(f"La activación de la fila {index} debe ser true o false.")
        model_weight = _number(item.get("strength_model", 1.0), f"Peso de modelo en fila {index}")
        clip_weight = _number(item.get("strength_clip", model_weight), f"Peso de CLIP en fila {index}")
        model_hash = validate_hash(item.get("hash"), optional=True)
        backend_file = item.get("backend_file", "")
        if backend_file:
            backend_file = _relative_name(backend_file)
        elif not isinstance(backend_file, str):
            raise VaultError(f"backend_file inválido en fila {index}.")
        if not model_hash and not backend_file:
            raise VaultError(f"La fila {index} requiere hash o backend_file.")
        name = item.get("name", backend_file or model_hash)
        if not isinstance(name, str) or len(name) > 2048:
            raise VaultError(f"Nombre inválido en fila {index}.")
        # Display-only keys may be retained by the UI; they never select a file.
        rows.append({"hash": model_hash, "backend_file": backend_file,
                     "name": name, "enabled": enabled,
                     "strength_model": model_weight, "strength_clip": clip_weight})
    return rows


def _folders():
    import folder_paths
    return folder_paths


def _normal_path(path):
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _inside(path, root):
    try:
        return os.path.commonpath((path, root)) == root
    except ValueError:
        return False


class LoraIndex:
    """Exact dropdown names plus configured roots; never resolve by basename."""
    def __init__(self, folders=None):
        self.folders = folders or _folders()
        self.roots = [_normal_path(path) for path in self.folders.get_folder_paths("loras")]
        self.names = {}
        for name in self.folders.get_filename_list("loras"):
            key = _relative_name(name).casefold()
            if key in self.names and self.names[key] != name:
                raise VaultError(f"Dos LoRAs tienen un nombre ambiguo en ComfyUI: {name}.")
            self.names[key] = name

    def resolve(self, name):
        key = _relative_name(name).casefold()
        exact = self.names.get(key)
        if exact is None:
            raise MissingLoraError(f"ComfyUI no ofrece esta LoRA: {name}. Actualiza el catálogo o vuelve a arrastrarla.")
        try:
            path = _normal_path(self.folders.get_full_path_or_raise("loras", exact))
        except (FileNotFoundError, OSError) as exc:
            raise MissingLoraError(f"El archivo de LoRA ya no está disponible: {exact}.") from exc
        if not any(_inside(path, root) for root in self.roots):
            raise VaultError("La LoRA resuelta queda fuera de las carpetas de LoRAs configuradas.")
        if not os.path.isfile(path):
            raise MissingLoraError(f"No existe el archivo de LoRA: {exact}.")
        return exact, path

    def from_metadata(self, record):
        if not isinstance(record, dict) or str(record.get("model_type", "")).lower() not in ("lora", "locon"):
            raise VaultError("El recurso de Vault no está clasificado como LoRA o LoCon.")
        locations = record.get("file_paths") or []
        if not isinstance(locations, list):
            raise VaultError("Vault devolvió ubicaciones de archivos inválidas.")
        paths = [record.get("file_path", ""), *locations]
        candidates = []
        for location in paths:
            if not isinstance(location, str) or not location or not os.path.isabs(location):
                continue
            physical = _normal_path(location)
            for root in self.roots:
                if not _inside(physical, root):
                    continue
                relative = os.path.relpath(physical, root).replace("\\", "/").casefold()
                exact = self.names.get(relative)
                if exact is None:
                    continue
                try:
                    offered, actual = self.resolve(exact)
                except MissingLoraError:
                    continue
                if actual == physical and offered not in candidates:
                    candidates.append(offered)
        if not candidates:
            raise MissingLoraError("La LoRA de Vault no está en el catálogo de ComfyUI. Revisa sus carpetas de modelos o actualiza el catálogo.")
        # A hash may legitimately refer to identical copies in different roots.
        # Use the first physical location recorded by Vault, without basename guessing.
        return candidates[0], self.resolve(candidates[0])[1]


def _hub_url(suffix, params=None):
    if suffix != "/models" and not re.fullmatch(r"/models/[0-9a-f]{64}(?:/thumbnail)?", suffix):
        raise VaultError("Ruta del puente de Vault no permitida.")
    return HUB_API + suffix + (("?" + urlencode(params)) if params else "")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _sync_metadata(model_hash):
    url = _hub_url("/models/" + validate_hash(model_hash))
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(Request(url, headers={"Accept": "application/json"}), timeout=2) as response:
            raw = response.read(MAX_HUB_BYTES + 1)
        if len(raw) > MAX_HUB_BYTES:
            raise HubUnavailable("La respuesta de Vault excede el límite del puente.")
        record = json.loads(raw)
    except HTTPError as exc:
        if exc.code == 404:
            raise MissingLoraError("Vault ya no contiene ese identificador de LoRA.") from exc
        raise HubUnavailable(f"Model Vault no pudo resolver la LoRA (HTTP {exc.code}).") from exc
    except (OSError, URLError, ValueError) as exc:
        raise HubUnavailable("No se pudo consultar Model Vault. Abre el Hub o restaura el archivo backend_file guardado.") from exc
    if not isinstance(record, dict) or validate_hash(record.get("hash")) != model_hash:
        raise VaultError("Vault devolvió un identificador distinto del solicitado.")
    return record


def resolve_row(row, index, lookup=None):
    expected_hash = row["hash"]
    saved_file = row["backend_file"]
    if saved_file:
        try:
            name, path = index.resolve(saved_file)
        except MissingLoraError:
            if not expected_hash:
                raise
            saved_file = ""
    if not saved_file:
        if not expected_hash:
            raise MissingLoraError("No se puede resolver la LoRA sin backend_file o hash.")
        name, path = index.from_metadata((lookup or _sync_metadata)(expected_hash))
    try:
        fingerprint = file_fingerprint(path)
        if expected_hash and _file_sha256(fingerprint) != expected_hash:
            raise VaultError(
                f"La LoRA {name} ya no coincide con el SHA-256 guardado. "
                "Restaura el archivo original o vuelve a seleccionar la LoRA en Model Vault."
            )
    except OSError as exc:
        raise VaultError(f"No se pudo verificar el archivo de LoRA {name}: {exc}") from exc
    return name, path, fingerprint


def _file_revision(stat):
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


def file_fingerprint(path):
    path = _normal_path(path)
    # Windows can report different timestamps from path-based stat and fstat.
    with open(path, "rb") as stream:
        return (path, *_file_revision(os.fstat(stream.fileno())))


@lru_cache(maxsize=128)
def _file_sha256(fingerprint):
    path = fingerprint[0]
    with open(path, "rb") as stream:
        if _file_revision(os.fstat(stream.fileno())) != fingerprint[1:]:
            raise VaultError("La LoRA cambió durante la verificación. Vuelve a ejecutar al terminar de copiarla.")
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if file_fingerprint(path) != fingerprint:
        raise VaultError("La LoRA cambió durante la verificación. Vuelve a ejecutar al terminar de copiarla.")
    return digest


def _tensor_bytes(data):
    if isinstance(data, dict):
        return sum(_tensor_bytes(value) for value in data.values())
    if isinstance(data, (list, tuple)):
        return sum(_tensor_bytes(value) for value in data)
    if hasattr(data, "numel") and hasattr(data, "element_size"):
        return data.numel() * data.element_size()
    return 0


class LoraCache:
    def __init__(self, max_entries=4, max_bytes=512 * 1024 * 1024):
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.entries = OrderedDict()
        self.bytes = 0
        self.lock = threading.RLock()

    def get(self, path, loader, *, verified_fingerprint=None):
        with self.lock:
            key = file_fingerprint(path)
            if verified_fingerprint is not None and key != verified_fingerprint:
                raise VaultError("La LoRA cambió antes de su carga; vuelve a ejecutar después de copiarla.")
            if key in self.entries:
                value, size = self.entries.pop(key)
                self.entries[key] = (value, size)
                return value
            # Discard stale revisions of this same path before loading another.
            for previous in list(self.entries):
                if previous[0] == key[0]:
                    _, size = self.entries.pop(previous)
                    self.bytes -= size
            value = loader(path)
            if file_fingerprint(path) != key:
                raise VaultError("La LoRA cambió durante su carga; vuelve a ejecutar cuando termine de copiarse.")
            size = _tensor_bytes(value)
            if size <= self.max_bytes and self.max_entries > 0:
                while self.entries and (len(self.entries) >= self.max_entries or self.bytes + size > self.max_bytes):
                    _, (_, removed_size) = self.entries.popitem(last=False)
                    self.bytes -= removed_size
                self.entries[key] = (value, size)
                self.bytes += size
            return value


_CACHE = LoraCache()


def _load_native(path):
    import comfy.utils
    return comfy.utils.load_torch_file(path, safe_load=True, return_metadata=True)


def _apply_native(model, clip, weights, model_weight, clip_weight, metadata):
    import comfy.sd
    return comfy.sd.load_lora_for_models(model, clip, weights, model_weight, clip_weight, lora_metadata=metadata)


def _patch_count(value, *, clip=False):
    if value is None:
        return 0
    patcher = value.patcher if clip else value
    patches = getattr(patcher, "patches", None)
    if not isinstance(patches, dict):
        return None
    return sum(len(entries) for entries in patches.values())


class AIHubVaultLoraStack:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"model": ("MODEL",), "stack_data": ("STRING", {
            "default": '{"version":1,"loras":[]}', "multiline": True})},
                "optional": {"clip": ("CLIP",)}}

    RETURN_TYPES = ("MODEL", "CLIP")
    RETURN_NAMES = ("model", "clip")
    FUNCTION = "apply_stack"
    CATEGORY = "model/loaders/AI Hub"
    DESCRIPTION = "Apply ordered LoRAs from Model Vault. Saved paths work without the Hub."

    @classmethod
    def VALIDATE_INPUTS(cls, stack_data):
        try:
            parse_stack(stack_data)
            return True
        except VaultError as exc:
            return str(exc)

    @classmethod
    def IS_CHANGED(cls, stack_data, **kwargs):
        rows = parse_stack(stack_data)
        # ComfyUI supplies linked inputs as None while computing IS_CHANGED.
        # Fingerprint every enabled nonzero row; apply_stack checks the real CLIP.
        active = [row for row in rows if row["enabled"] and (row["strength_model"] != 0 or row["strength_clip"] != 0)]
        index = LoraIndex() if active else None
        fingerprints = [resolve_row(row, index)[2] for row in active]
        content = json.dumps([rows, fingerprints], sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(content).hexdigest()

    def apply_stack(self, model, stack_data, clip=None):
        rows = parse_stack(stack_data)
        if clip is None and any(row["enabled"] and row["strength_model"] == 0 and row["strength_clip"] != 0 for row in rows):
            raise VaultError("Hay una LoRA con peso solo de CLIP; conecta el encoder CLIP o ajusta ese peso a cero.")
        active = [row for row in rows if row["enabled"] and (row["strength_model"] != 0 or (clip is not None and row["strength_clip"] != 0))]
        if not active:
            return model, clip
        index = LoraIndex()
        for position, row in enumerate(active, 1):
            name, path, fingerprint = resolve_row(row, index)
            before_model = _patch_count(model)
            before_clip = _patch_count(clip, clip=True)
            try:
                weights, metadata = _CACHE.get(path, _load_native, verified_fingerprint=fingerprint)
                patched_model, patched_clip = _apply_native(model, clip, weights,
                    row["strength_model"], row["strength_clip"], metadata)
            except VaultError:
                raise
            except Exception as exc:
                raise VaultError(f"No se pudo aplicar la LoRA {name}: {exc}") from exc
            after_model = _patch_count(patched_model)
            after_clip = _patch_count(patched_clip, clip=True)
            detectable = all(value is not None for value in (before_model, before_clip, after_model, after_clip))
            model_applied = row["strength_model"] != 0 and after_model != before_model
            clip_applied = clip is not None and row["strength_clip"] != 0 and after_clip != before_clip
            if detectable and not model_applied and not clip_applied:
                raise VaultError(f"La LoRA {name} no aplicó ningún tensor compatible. Revisa su arquitectura y el modelo/CLIP conectados.")
            model, clip = patched_model, patched_clip
        return model, clip


async def _fetch_hub(suffix, params=None, *, binary=False):
    import aiohttp
    timeout = aiohttp.ClientTimeout(total=8, connect=2)
    try:
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.get(_hub_url(suffix, params), allow_redirects=False) as response:
                if response.status == 404:
                    raise MissingLoraError("El recurso ya no está disponible en Model Vault.")
                if response.status != 200:
                    raise HubUnavailable(f"Model Vault respondió HTTP {response.status}.")
                chunks = []
                length = 0
                async for chunk in response.content.iter_chunked(65536):
                    length += len(chunk)
                    if length > MAX_HUB_BYTES:
                        raise HubUnavailable("La respuesta de Model Vault excede el límite del puente.")
                    chunks.append(chunk)
                raw = b"".join(chunks)
                if len(raw) > MAX_HUB_BYTES:
                    raise HubUnavailable("La respuesta de Model Vault excede el límite del puente.")
                if binary:
                    content_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                    if content_type not in ("image/png", "image/jpeg", "image/webp", "image/gif", "image/avif"):
                        raise VaultError("Model Vault no devolvió una miniatura de imagen compatible.")
                    return raw, content_type
                return json.loads(raw)
    except (aiohttp.ClientError, TimeoutError, OSError) as exc:
        raise HubUnavailable("Model Vault no está disponible. Abre AI Hub en 127.0.0.1:9753; las LoRAs guardadas siguen funcionando sin él.") from exc
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise HubUnavailable("Model Vault devolvió una respuesta JSON inválida.") from exc


def _public_record(record, index):
    model_hash = validate_hash(record.get("hash"))
    backend_file, _ = index.from_metadata(record)
    return {"hash": model_hash, "backend_file": backend_file,
            "name": record.get("display_name") or record.get("name") or backend_file,
            "base_model": record.get("base_model") or "Unknown",
            "model_type": record.get("model_type"), "triggers": record.get("triggers") or "",
            "thumbnail_url": f"/aihub-vault/models/{model_hash}/thumbnail" if record.get("has_thumbnail") else None}


def register_routes():
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return
    from aiohttp import web
    from server import PromptServer
    if PromptServer.instance is None:
        return
    routes = PromptServer.instance.routes

    def guarded(handler):
        @wraps(handler)
        async def wrapped(request):
            try:
                return await handler(request)
            except VaultError as exc:
                return web.json_response({"error": str(exc)}, status=exc.status)
        return wrapped

    @routes.get("/aihub-vault/config")
    @guarded
    async def config(request):
        return web.json_response({"schema_version": 1, "vault_url": HUB_ORIGIN + "/vault", "api_url": "/aihub-vault"})

    @routes.get("/aihub-vault/models")
    @guarded
    async def models(request):
        params = {"q": request.query.get("q", "")[:200], "arch": request.query.get("arch", "")[:100]}
        payload = await _fetch_hub("/models", params)
        if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
            raise HubUnavailable("El catálogo de Model Vault no tiene un formato válido.")
        index = LoraIndex()
        found = []
        for record in payload["models"]:
            if not isinstance(record, dict) or str(record.get("model_type", "")).lower() not in ("lora", "locon"):
                continue
            try:
                found.append(_public_record(record, index))
            except VaultError:
                # Catalog shows only present LoRAs offered by this ComfyUI instance.
                continue
        return web.json_response({"models": found, "total": len(found)})

    @routes.get("/aihub-vault/models/{model_hash}/thumbnail")
    @guarded
    async def thumbnail(request):
        model_hash = validate_hash(request.match_info["model_hash"])
        raw, content_type = await _fetch_hub(f"/models/{model_hash}/thumbnail", binary=True)
        return web.Response(body=raw, content_type=content_type, headers={"Cache-Control": "private, max-age=300"})

    @routes.get("/aihub-vault/models/{model_hash}")
    @guarded
    async def detail(request):
        model_hash = validate_hash(request.match_info["model_hash"])
        record = await _fetch_hub("/models/" + model_hash)
        if not isinstance(record, dict) or validate_hash(record.get("hash")) != model_hash:
            raise VaultError("Model Vault devolvió un identificador diferente del solicitado.")
        return web.json_response(_public_record(record, LoraIndex()))

    _ROUTES_REGISTERED = True
