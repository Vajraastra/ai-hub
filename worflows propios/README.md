# Workflows y nodos propios de AI Hub

Abre `Anima - modular img2img + SnapRef + Vault.json` desde la Biblioteca de ComfyUI. El workflow abre en **Texto → imagen**, con **Pose** apagada y **Generar** como tarea. Incluye cuatro editores Paint, un asistente para preparar texto y un retoque opcional por máscara.

## Crear datasets de imágenes

### Dataset - Preparar imágenes (modular)

Abre **Dataset - Preparar imágenes** para preparar una imagen o una carpeta entera. Cada paso tiene su propio interruptor; lo apagado no se ejecuta (BiRefNet y Z-Image ni se cargan).

1. **Fuente.** *Imagen única* usa el archivo subido. *Carpeta* recorre la ruta indicada: deja el índice en 0 con control `increment` y pon en **Batch count** el total que muestra el nodo de avance. Cada ejecución procesa la siguiente imagen y guarda con su nombre original; si pasas del total, vuelve a empezar.
2. **Quitar fondo** con BiRefNet.
3. **Ajustar medidas.** Tamaño exacto (832 × 1248 de inicio). *Contener* deja margen, *Cubrir y recortar* llena el lienzo. *Encuadrar al sujeto* recorta primero al contorno visible.
4. **Fondo nuevo.** Escribe un prompt por línea (o indica un `.txt`). *Aleatorio* elige por semilla; *En orden* usa semilla mod nº de prompts, con control `increment` o enlazando el `indice` de la fuente. Z-Image Turbo genera el fondo al tamaño ya ajustado y solo reemplaza lo transparente. Si no quitas el fondo, rellena únicamente los márgenes del lienzo.
5. **Guardar.** PNG en `output/<subcarpeta>` (inicial `datasets/preparadas`). Las zonas vacías se rellenan con `#RRGGBB` o quedan con alfa si escribes `transparente`. El prompt del fondo va en los metadatos del PNG (`aihub_fondo`). La carpeta resultante sirve de origen para **Dataset - Describir carpeta**.

El ajuste de medidas va antes del fondo nuevo para que el fondo se genere al tamaño final y no haya bandas de color. Reinicia ComfyUI si ya estaba abierto al instalar los nodos.

### Dataset - Quitar fondo y ajustar lienzo (simple)

Abre **Dataset - Quitar fondo y ajustar lienzo** para preparar un PNG antes de describirlo.

1. Sube la imagen y deja **BiRefNet** activo para quitar el fondo. Selecciona **Conservar** para ampliar solo el lienzo con la imagen original.
2. Fija ancho y alto en píxeles. El ajuste inicial es **832 × 1248**. La imagen se escala proporcionalmente para caber centrada, y el margen reserva espacio a cada lado como porcentaje del lienzo.
3. Indica un color `#RRGGBB` para una salida RGB o escribe `transparente` para guardar con alfa. Pulsa **Ejecutar**. Los PNG quedan en `output/datasets/preparadas`, carpeta que puedes usar como origen en el siguiente workflow.

El lienzo se amplía con color o transparencia. La operación es individual y reutiliza el peso local `birefnet.safetensors`. Reinicia ComfyUI si ya estaba abierto al instalar el nodo.

Abre **Dataset - Describir carpeta** en la Biblioteca de ComfyUI.

1. Pega la ruta completa en **Carpeta origen** y elige **Descripción LLM** para frases de Qwen3-VL o **Etiquetas WD** para etiquetas de WD/EVA02.
2. Escribe un **Nombre dataset** y pulsa **Ejecutar**. El resultado indica la ruta, el conteo y un ejemplo.
3. En `output/datasets/<nombre>` quedan las copias originales y los TXT UTF-8 con el mismo nombre base. Activa **Incluir subcarpetas** para conservar también su organización.

La instrucción del LLM es editable y de forma inicial pide descripciones en inglés. El **Token activación** es opcional y se antepone en ambos métodos. Ejecuta otra vez con los mismos ajustes para completar un lote pendiente, conservando los pares ya guardados. Usa otro nombre para comparar métodos o cambiar los ajustes.

Si ComfyUI estaba abierto al instalar, detén e inicia el servidor para registrar el nodo.

## Z-Image Turbo · realismo guiado

Abre **Z-Image Turbo - Realismo guiado** desde la Biblioteca de ComfyUI. Escribe el prompt en **01**, elige el formato y pulsa **Ejecutar**. El formato 2:3 a 1 MP da 832 × 1248.

- **02 · Img2img.** Selecciona **Usar img2img** y sube la foto de partida. Denoise ajusta cuánto cambia. El encuadre se recorta al centro según el formato de 01.
- **03 · Pose.** Enciende **Usar guía de pose** y carga un mapa OpenPose o de profundidad con la proporción de salida. Se combina con texto o con img2img. El ejemplo es una adaptación del [mapa de VideoX-Fun](https://github.com/aigc-apps/VideoX-Fun/blob/main/asset/pose.jpg) con licencia Apache 2.0. La fuerza se ajusta en 07.
- **04 · Resultado.** El PNG se guarda en `propios/z-image-turbo` con `-con-pose` o `-sin-pose`.
- **05 · Retoque.** Elige **Retocar PNG** en **Tarea** (03). Abre el editor, carga la foto, pinta una zona, pulsa **Save** y describe el cambio. Pulsa **Ejecutar** para guardar otro PNG.
- **06 · LoRAs.** La pila abre vacía. Agrega LoRAs compatibles con Z-Image Turbo desde Model Vault.

Usa el modelo local BF16, Qwen3-4B, el VAE `ae.safetensors` y el ControlNet Fun Union V1.

## Anima · empezar

Sigue los grupos numerados. En **01 · Ruta**, elige la entrada de generación. En **02 · Prompt**, escribe el texto. Ajusta el tamaño en **02** para texto a imagen o en **04** para img2img y SnapRef. Si quieres guiar la postura, en **03 · Pose** enciende **Usar guía de pose** y carga la imagen en el mismo grupo. Prepara los otros grupos activos según la entrada elegida y pulsa **Generar** en ComfyUI. El nombre de la salida incluye `-con-pose` o `-sin-pose`.

Los grupos opcionales muestran **ACTIVO** o **APAGADO** en el encabezado. Cambia la entrada para controlar **img2img** y **SnapRef**. **Retocar PNG** activa el retoque por máscara.

| Ruta | Entrada y ajustes iniciales |
|---|---|
| **Texto → imagen** — predeterminada | Prompt y ruido nuevo, sin imagen inicial. Tamaño propio **832 × 1248** y denoise **1.0**. |
| **img2img** | Composición guardada de su editor de imagen. Denoise ajustable desde el selector, inicialmente **0.30**. |
| **SnapRef** | Tres editores de referencia independientes, pesos **1 / 0 / 0**, modo **char** y **fidelity 1**. Ruido inicial con denoise **1.0** y tamaño propio **832 × 1248**. |
| **img2img + SnapRef** | Parte de la composición de img2img con su tamaño y denoise, y aplica las referencias de SnapRef. |

En **TAMAÑO TEXTO → IMAGEN** y **TAMAÑO SNAPREF**, cambia el ancho y el alto por separado para cada ruta. En **TAMAÑO IMG2IMG**, **Proporcional** conserva el encuadre a ~1 MP. **Exacto** usa el ancho y el alto indicados y recorta al centro si cambia la proporción. Introduce medidas en píxeles que sean múltiplos de 16, como 768 × 1152, 1024 × 1024 o 1152 × 768.

En SnapRef, usa vistas del mismo personaje. Puedes combinar un primer plano del rostro con una vista de cuerpo entero del personaje llevando el atuendo. Cada peso controla cuánto aporta la imagen completa. Describe el lugar y los cambios de ropa en el prompt positivo. Para obtener una descripción del lugar, puedes analizar su foto desde un editor SnapRef con el peso en cero y aprovechar el texto en el positivo. Cada referencia de generación se reduce hasta ~1 MP y el peso cero la excluye. [Referencia del autor](https://github.com/ArcAnima/SnapRef#multi-reference).

## Pose opcional

Enciende **Usar guía de pose** en **03 · Pose** y elige el PNG en **Guía PNG · subir imagen**. El grupo abre con el parche **Toyxyz 3D** y un PNG de ejemplo en proporción 2:3. Usa la imagen de un maniquí sombreado sobre negro como guía. El parche pesa **51.1 MB**. [Guía y workflow del autor](https://huggingface.co/toyxyz/Anima_ControlNet-LLLite/blob/main/example_workflow/README.md#3d-pose-example-workflow)

Para usar un esqueleto, selecciona el parche **Kohya OpenPose** de **23.3 MB** y carga un mapa del mismo tipo. El Taller Anima permite dibujarlo o importarlo y guardarlo como PNG. El peso de Kohya da una guía más suave. [Peso OpenPose y límites](https://huggingface.co/kohya-ss/Anima-LLLite/blob/main/PREVIEW3.md#3-pose--姿勢)

Puedes activar Pose en cualquiera de las cuatro rutas, incluida SnapRef. Usa la misma relación de aspecto para la guía y la salida. Evita instrucciones de postura que contradigan la guía. La fuerza y el intervalo de pose se ajustan en **07 · Ajustes avanzados**.

## Retoque después de generar

1. Guarda la imagen que quieras retocar. En el selector **Tarea**, elige **Retocar PNG**.
2. En **RETOQUE**, abre **Open mask editor**, carga el PNG, pinta solo la zona que quieres editar y guarda la máscara.
3. Escribe el cambio en **Qué cambiar dentro de la máscara**. Pulsa **Generar** en ComfyUI. El resultado se guarda con el prefijo `propios/anima-modular/retoque`.
4. Elige **Generar** en el selector **Tarea** para volver a tu ruta y al estado de Pose anterior.

El retoque usa el tamaño natural del recorte, ajustado a un múltiplo de 16, y reintegra la zona de la máscara. La salida conserva las dimensiones del PNG. El denoise inicial es **0.35**. Empieza con una zona pequeña para mantener la relación con el resto del dibujo.

## Editar las imágenes

Pulsar **Open Paint** en cualquiera de los cuatro editores. La goma borra píxeles de la capa seleccionada; **AI Remove Background** quita su fondo automáticamente. Elegir blanco o gris como color de fondo del documento y pulsar **Save** antes de usar esa imagen.

**Add Image** agrega una capa: ocultar o eliminar la referencia anterior al sustituirla para evitar superponer dos dibujos. El fondo del documento rellena las zonas borradas al guardar. Después de **Save** en Paint, guardar el workflow con **Ctrl+S** para conservar las referencias a sus archivos. Cada editor tiene su propio proyecto. En los workflows actualizados, cada **Save** conserva una versión nueva de la composición y sus archivos de capa, de modo que una copia del workflow conserva su imagen original hasta actualizarla. Si falta la composición de una entrada activa, ComfyUI pide abrir Paint y guardarla antes de generar. Las cuatro entradas empiezan con la ilustración adulta de prueba de 512 × 768.

La goma y quitar fondo preparan las entradas de img2img, cuya generación abarca la imagen completa. Usa **Retocar PNG** para limitar la edición a una máscara.

Acercar la vista del lienzo para ver **Open Paint** y las miniaturas; Comfy oculta detalles con un zoom lejano. El encabezado de Paint puede seguir mostrando **1024 × 1024** después de restaurar otro tamaño. Comprobar las propiedades del documento o del archivo para conocer la resolución efectiva.

## Imagen → prompt opcional

1. Guardar la imagen en Paint y elegir uno de los cuatro editores en **Imagen a analizar**, dentro del grupo **ASISTENTE**.
2. Pulsar **Describir imagen (LLM)** para obtener una descripción en inglés con el modelo de visión **Qwen3VL** existente, u **Obtener etiquetas (WD)** para extraer etiquetas con **WD/EVA02** en CPU. Cada botón encola su análisis aparte; generar una imagen no inicia esos análisis.
3. Revisar y editar el resultado. Las etiquetas pueden contener errores y la descripción puede omitir detalles; el texto queda disponible para corregirlo antes de usarlo.
4. Pulsar **Usar en prompt positivo** para copiar explícitamente el resultado al prompt común. Esta acción reemplaza ese texto; revisar también los activadores de las LoRAs. Guardar con **Ctrl+S** para conservarlo.

El texto del asistente sirve en las cuatro rutas de generación. Si hay una falla transitoria al consultar la cola, el asistente vuelve a consultar el mismo análisis. Al cambiar de editor, solicita otro análisis antes de copiar el último resultado generado al positivo.

## LoRAs del Vault

En el stack, pulsar **Agregar LoRA** para abrir nuestro **Model Vault** del Hub, con miniaturas y filtros de arquitectura y carpetas. Clic derecho en una tarjeta → **Agregar al stack**. La ventana permanece abierta para agregar más LoRAs; el clic normal muestra los detalles.

Cerrar el selector para ajustar pesos, activar o desactivar filas, reordenarlas o quitarlas. Estas acciones no modifican los archivos de modelos. Qwen3 no está conectado al stack: las LoRAs se aplican al modelo de Anima. Añadir sus activadores al prompt cuando corresponda; el stack no modifica automáticamente el texto.

## Instalación y archivos

Código propio: `nodos/aihub_vault/`. Terceros: `nodos/terceros/snapref/` (Apache 2.0) y `nodos/terceros/ComfyUI-Pixaroma/` (MIT). Se enlazan desde `apps/comfyui/custom_nodes/` sin modificar el núcleo de ComfyUI.

Pixaroma requiere `imageio-ffmpeg` en el entorno Python de ComfyUI. Para quitar fondo se reutiliza BiRefNet estándar en `E:/Models/background_removal/birefnet.safetensors`. [Proyecto de Pixaroma](https://github.com/pixaroma/ComfyUI-Pixaroma).

El asistente reutiliza **`qwen3vl_8b_fp8_scaled.safetensors`** ya disponible y los archivos **`model.onnx`** y **`selected_tags.csv`** de WD/EVA02. Modelo y vocabulario WD están centralizados en **`E:/Models/taggers/wd-eva02-large-tagger-v3/`** mediante enlaces físicos a los archivos locales existentes. El asistente reutiliza las dependencias y los pesos ya instalados. [Modelo WD del autor](https://huggingface.co/SmilingWolf/wd-eva02-large-tagger-v3).

El JSON de Paint necesita también sus PNG de capas y composiciones en **`apps/comfyui/input/pixaroma/`**. Copiar sólo el JSON no transporta esas imágenes. Conservar archivos e identificadores independientes para cada editor. **Save** compone una imagen opaca sobre el color de fondo elegido; **Transparent BG** afecta la descarga a disco del editor.

Después de instalar o cambiar código Python, reiniciar ComfyUI; los cambios de interfaz requieren recargar la pestaña. Las filas guardadas con un archivo válido funcionan sin el Hub. Si la fila tiene SHA-256, el nodo verifica que el contenido coincida con la tarjeta. Abrir el selector o resolver una tarjeta nueva necesita el Vault del Hub en el puerto local 9753.

## Archivos

- `Anima - modular img2img + SnapRef + Vault.json` reúne las cuatro rutas, Pose, el retoque por máscara y el asistente de prompt.
- `Anima - exportar personaje.json` conserva la receta anterior y usa la referencia de ejemplo instalada en la raíz de input.
- `QA - editor Pixaroma.json` y `QA - Anima tres rutas y asistente.json` están en la Biblioteca. Cada workflow de QA usa imágenes separadas del principal.
- `pruebas/diagnostico-manos-20261117/`: comparación anterior de denoise.
- `pruebas/modular-20261117/`: solicitudes e imágenes del workflow anterior, antes de separar sus entradas.
- `pruebas/vault-picker-20261117/`: evidencia del selector de LoRAs.
- `pruebas/separate-routes-20261117/`: diseño anterior con cuatro LoadImage separados.
- `pruebas/pixaroma-editor-20261118/`: pruebas anteriores de goma, persistencia, eliminación de fondo y comparación de píxeles.
- `pruebas/classic-caption-20261118/`: clásica desde la interfaz, análisis WD/Qwen3VL, copia y persistencia del resultado, y regresiones de las otras rutas.
- `TASKS.md`: comprobaciones abiertas. `BITACORA.md`: hallazgos y límites de las pruebas.

## Copias de la Biblioteca y archivos locales

La fuente de los workflows vive aquí. En una instalación limpia, importa los JSON en la Biblioteca, enlaza los directorios de nodos y selecciona tus imágenes o mapas de pose. Los pesos, los archivos de entrada que generan los editores y las salidas se guardan en la instalación local.

Pixaroma se integra como código del proyecto desde la revisión upstream `1f10111`, con los cambios locales del editor y el retoque. La licencia MIT acompaña al código.
