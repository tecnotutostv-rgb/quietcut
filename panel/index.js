// QuietCut — Adobe Premiere Pro UXP panel for local silence cutting.
//
// Workflow: Read active sequence → Analyze (FFmpeg silencedetect + optional local Whisper) →
// interactive waveform preview → Apply cuts in place (creates an automatic backup sequence
// so "Undo" restores the timeline cleanly).
//
// Premiere UXP transaction rules:
// - Actions are created inside project.lockedAccess() and executed with
//   project.executeTransaction() with zero awaits inside.
// - Within a single transaction, createOverwriteItemAction reads the clip In/Out points
//   that existed BEFORE that transaction started, so setting In/Out and overwriting must
//   live in separate transactions (or pipeline the next clip's In/Out onto the current
//   overwrite transaction, verified via verifyPlacements()).
// - Network calls use http://localhost:47620.

const PANEL_VERSION = "0.1.0";
const ENGINE_URL = "http://localhost:47620";
const MARKER_NAME = "QuietCut: silence";
const PLACEMENTS_PER_BATCH = 20;
const TICKS_PER_SECOND = 254016000000;

const ppro = require("premierepro");

const DEFAULT_PARAMS = {
  thresholdDb: -27,
  minSilence: 0.2,
  minSpeech: 0.1,
  padBefore: 0,
  padAfter: 0,
};
const MS_KEYS = ["minSilence", "minSpeech", "padBefore", "padAfter"];

const STORAGE_PRESETS = "quietcut.presets";
const STORAGE_TRACKS = "quietcut.analysisTracks";
const STORAGE_BACKUPS = "quietcut.backups";
const STORAGE_FAST_PASTE = "quietcut.fastPaste";

// ---------------------------------------------------------------- Localization (EN / ES)

const I18N = {
  en: {
    subtitle: "Local silence cutter",
    settingsTitle: "Settings",
    uiLang: "Interface language",
    whisperLang: "Whisper language",
    showLog: "Show activity log (useful for troubleshooting)",
    liteMode: "Lightweight UI: disable rounded corners & gradients",
    followPremiere: "Sync playhead indicator with Premiere timeline",
    markSequence: "Add timeline markers on detected silences",
    seqTitle: "Sequence",
    seqUnread: "(not read yet)",
    btnRead: "Read active sequence",
    applyTo: "Apply to:",
    scopeFull: "Full sequence",
    scopeSelection: "Selected clips",
    scopeInOut: "In / Out range",
    scopeSelHint: "Select one or more clips on the timeline and click Analyze. Everything else stays untouched.",
    scopeInOutHint: "Set In (I) and Out (O) points on the timeline and click Analyze. Everything else stays untouched.",
    tracksNote: "Audio tracks used to detect speech:",
    presetTitle: "Preset",
    unsavedChanges: "unsaved changes",
    btnSavePreset: "Save to preset",
    btnResetPreset: "Discard changes",
    presetPlaceholder: "Preset name (e.g. Podcast)",
    btnCreatePreset: "Create",
    btnRenamePreset: "Rename",
    btnDeletePreset: "Delete",
    paramsTitle: "Parameters",
    thresholdDb: "Silence threshold (dB)",
    minSilence: "Remove silences longer than (ms)",
    minSpeech: "Keep speech longer than (ms)",
    padBefore: "Padding before speech (ms)",
    padAfter: "Padding after speech (ms)",
    protectWords: "Protect words (never cut inside a word recognized by local Whisper)",
    tightCut: "Tight voice cuts (snap cuts right to speech edges, trimming breaths & clicks)",
    btnAutoThreshold: "Auto threshold",
    btnAnalyze: "Analyze",
    previewTitle: "Preview",
    waveFit: "Fit",
    viewVoice: "View: voice",
    viewDb: "View: dB",
    legKept: "Kept",
    legCut: "Cut",
    legSound: "Sound inside cut (boosted)",
    legSaved: "Saved",
    legThreshold: "Threshold",
    legOutside: "Untouched",
    followPlayback: "Follow Premiere playback",
    waveHelp: "Scroll wheel: zoom at pointer · Shift + wheel: pan · Drag the yellow line to adjust threshold (re-analyzes automatically) · Click or drag on waveform to scrub Premiere playhead.",
    listHelp: "Click any cut to jump there in Premiere. If you hear something worth keeping (amber bars inside red), click \"Save\" to preserve it.",
    btnApply: "Apply cuts",
    logTitle: "Log",
    btnCopyLog: "Copy log",
    btnClearLog: "Clear",
    btnUndo: "↶ Undo",
    btnKeep: "✓ Keep changes",
    engineNoFfmpeg: "engine missing FFmpeg",
    engineOff: "engine offline",
    engineReady: "engine",
    whisperMissingHint: "Whisper is not installed (optional). Run the installer with Whisper to enable Protect Words & Auto threshold.",
    whisperDownloadHint: "Whisper ready ({device}) · ~1.6 GB model downloads on first use",
    whisperReadyHint: "Whisper ready ({device})",
    levelLoud: "⚠ audible sound",
    levelSoft: "faint sound",
    levelSilent: "silence",
    noAudio: "no audio",
    saveBtn: "Save",
    cutAgainBtn: "Cut again",
    savedPrefix: "Saved",
    readoutUntouched: "untouched",
    readoutCut: "cut",
    readoutKept: "kept",
    thresholdLabel: "Threshold",
    outOfView: " (out of view)",
  },
  es: {
    subtitle: "Recorte local de silencios",
    settingsTitle: "Configuración",
    uiLang: "Idioma de la interfaz",
    whisperLang: "Idioma de Whisper",
    showLog: "Mostrar el registro de actividad (sirve para revisar errores)",
    liteMode: "Diseño ligero: sin esquinas redondeadas ni degradados",
    followPremiere: "Seguir el cabezal de Premiere en el gráfico",
    markSequence: "Marcar los silencios en la secuencia de Premiere",
    seqTitle: "Secuencia",
    seqUnread: "(sin leer)",
    btnRead: "Leer la secuencia activa",
    applyTo: "Aplicar a:",
    scopeFull: "Toda la secuencia",
    scopeSelection: "Clips seleccionados",
    scopeInOut: "Entrada–salida",
    scopeSelHint: "Selecciona uno o más clips en la línea de tiempo y pulsa Analizar. Lo demás no se toca.",
    scopeInOutHint: "Marca entrada (I) y salida (O) en la secuencia y pulsa Analizar. Lo demás no se toca.",
    tracksNote: "Pistas de audio que se usan para detectar la voz:",
    presetTitle: "Modo",
    unsavedChanges: "cambios sin guardar",
    btnSavePreset: "Guardar en este modo",
    btnResetPreset: "Deshacer cambios",
    presetPlaceholder: "Nombre (p. ej. Podcast)",
    btnCreatePreset: "Crear",
    btnRenamePreset: "Renombrar",
    btnDeletePreset: "Eliminar",
    paramsTitle: "Parámetros",
    thresholdDb: "Umbral de silencio (dB)",
    minSilence: "Eliminar silencios más largos que (ms)",
    minSpeech: "Mantener voz más larga que (ms)",
    padBefore: "Relleno antes (ms)",
    padAfter: "Relleno después (ms)",
    protectWords: "Proteger palabras (no cortar ninguna palabra que oiga Whisper en local)",
    tightCut: "Corte al ras (cada corte pegado a la voz, quitando respiraciones y chasquidos)",
    btnAutoThreshold: "Umbral automático",
    btnAnalyze: "Analizar",
    previewTitle: "Vista previa",
    waveFit: "Todo",
    viewVoice: "Vista: voz",
    viewDb: "Vista: dB",
    legKept: "Se queda",
    legCut: "Se corta",
    legSound: "Sonido en lo cortado (aumentado)",
    legSaved: "Salvado",
    legThreshold: "Umbral",
    legOutside: "No se toca",
    followPlayback: "Seguir la reproducción de Premiere",
    waveHelp: "Rueda del ratón: acercar/alejar · Mayús + rueda: moverse · Arrastra la línea amarilla para cambiar el umbral (reanaliza solo) · Clic o arrastra en el gráfico para mover el cabezal.",
    listHelp: "Clic en un corte para escucharlo en Premiere. Si oyes algo que quieras dejar (barras ámbar dentro del rojo), pulsa «Salvar».",
    btnApply: "Aplicar cortes",
    logTitle: "Registro",
    btnCopyLog: "Copiar registro",
    btnClearLog: "Limpiar",
    btnUndo: "↶ Deshacer",
    btnKeep: "✓ Listo, me quedo así",
    engineNoFfmpeg: "motor sin FFmpeg",
    engineOff: "motor apagado",
    engineReady: "motor",
    whisperMissingHint: "Whisper no está instalado (opcional). Ejecuta el instalador con Whisper para activar Proteger palabras y Umbral automático.",
    whisperDownloadHint: "Whisper listo ({device}) · el modelo (~1.6 GB) se descarga en el primer uso",
    whisperReadyHint: "Whisper listo ({device})",
    levelLoud: "⚠ se oye algo",
    levelSoft: "algo bajito",
    levelSilent: "silencio",
    noAudio: "sin audio",
    saveBtn: "Salvar",
    cutAgainBtn: "Volver a cortar",
    savedPrefix: "Salvado",
    readoutUntouched: "no se toca",
    readoutCut: "se corta",
    readoutKept: "se conserva",
    thresholdLabel: "Umbral",
    outOfView: " (fuera de vista)",
  },
};

const $ = (id) => document.getElementById(id);

function readStorage(key, fallback) {
  try {
    const v = localStorage.getItem(key);
    return v ? JSON.parse(v) : fallback;
  } catch (_e) {
    return fallback;
  }
}

function writeStorage(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (_e) {
    /* non-critical */
  }
}

let uiLang = readStorage("quietcut.uiLang", (navigator.language || "").toLowerCase().startsWith("es") ? "es" : "en");
if (!I18N[uiLang]) uiLang = "en";
const tr = (key) => (I18N[uiLang] && I18N[uiLang][key]) || I18N.en[key] || key;

// ---------------------------------------------------------------- Session state

let currentSeq = null;
let currentPlan = null;
let busy = false;
let whisperAvailable = false;

let logLines = [];
let logTimer = null;

function flushLog() {
  logTimer = null;
  $("logArea").value = logLines.join("\n");
  $("logArea").scrollTop = $("logArea").scrollHeight;
}

function log(text) {
  const time = new Date().toTimeString().slice(0, 8);
  logLines.push(time + "  " + text);
  if (logLines.length > 500) logLines = logLines.slice(-500);
  if (!logTimer && !$("logCard").classList.contains("hidden")) {
    logTimer = setTimeout(flushLog, 250);
  }
}

function setVisible(id, visible) {
  const el = $(id);
  if (!el || el.classList.contains("hidden") === !visible) return;
  el.classList.toggle("hidden", !visible);
}

// Memoized DOM writes to avoid triggering redundant UXP layout/paint cycles in Premiere.
function setStyle(el, prop, value) {
  const cache = el._s || (el._s = {});
  if (cache[prop] !== value) {
    cache[prop] = value;
    el.style[prop] = value;
  }
}
function setText(el, value) {
  if (el._t !== value) {
    el._t = value;
    el.textContent = value;
  }
}
function setHtml(el, value) {
  if (el._h !== value) {
    el._h = value;
    el.innerHTML = value;
  }
}

function escapeHtml(t) {
  return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// Place status/error banners right above whichever button triggered the action.
function placeMessagesNear(btn) {
  const box = $("messagesBox");
  let anchor = btn || null;
  if (anchor) {
    const p = anchor.parentNode;
    if (p && p.classList && p.classList.contains("row")) anchor = p;
    for (let n = anchor; n && n.id !== "content"; n = n.parentNode) {
      if (n.id === "undoBar") anchor = n;
    }
  }
  try {
    if (anchor && anchor.id === "undoBar") $("content").appendChild(box);
    else if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(box, anchor);
    else $("messagesHome").parentNode.insertBefore(box, $("messagesHome").nextSibling);
  } catch (_e) {
    /* keep current position */
  }
}

function messagesAreVisible() {
  for (let n = $("messagesBox"); n && n.id !== "content"; n = n.parentNode) {
    if (n.classList && n.classList.contains("hidden")) return false;
  }
  return true;
}

function showError(msg) {
  if (msg && !busy && !messagesAreVisible()) placeMessagesNear(null);
  $("errorBox").textContent = msg || "";
  setVisible("errorBox", !!msg);
  if (msg) log("ERROR: " + msg);
}

function showDone(msg) {
  $("doneBox").textContent = msg || "";
  setVisible("doneBox", !!msg);
}

let progressBase = "";
let engineProgress = null;
let progressSince = 0;
let progressTimer = null;

function renderProgress() {
  const el = $("progressBox");
  if (!progressBase) {
    if (el.textContent) el.textContent = "";
    setVisible("progressBox", false);
    return;
  }
  let t = engineProgress && engineProgress.text ? engineProgress.text : progressBase;
  if (engineProgress && engineProgress.text && typeof engineProgress.fraction === "number") {
    t += " " + Math.round(engineProgress.fraction * 100) + "%";
  }
  const s = Math.floor((Date.now() - progressSince) / 1000);
  if (s >= 2) t += " · " + (s < 60 ? s + "s" : Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"));
  if (el.textContent !== t) el.textContent = t;
  setVisible("progressBox", true);
}

function setProgress(text) {
  if (text && !progressBase) progressSince = Date.now();
  progressBase = text || "";
  engineProgress = null;
  if (progressBase && !progressTimer) progressTimer = setInterval(renderProgress, 1000);
  if (!progressBase && progressTimer) {
    clearInterval(progressTimer);
    progressTimer = null;
  }
  renderProgress();
}

let pollingProgress = false;
async function pollEngineProgress() {
  if (pollingProgress || !progressBase) return;
  pollingProgress = true;
  try {
    const d = await (await fetch(ENGINE_URL + "/progress")).json();
    if (d && d.ok && progressBase) {
      engineProgress = d.text ? d : null;
      renderProgress();
    }
  } catch (_e) {
    /* ignore */
  } finally {
    pollingProgress = false;
  }
}

function fmtSec1(ms) {
  return (ms / 1000).toFixed(1) + "s";
}

function ticksToSec(ticks) {
  return Number(ticks) / TICKS_PER_SECOND;
}

function fmtTime(sec) {
  const m = Math.floor(sec / 60);
  const rem = sec - m * 60;
  return m + ":" + rem.toFixed(2).padStart(5, "0");
}

function buttonFromEvent(ev) {
  for (let n = ev && (ev.currentTarget || ev.target); n && n.classList; n = n.parentNode) {
    if (n.classList.contains("btn")) return n;
  }
  return null;
}

function runAction(fn) {
  return async (ev) => {
    if (busy) return;
    busy = true;
    const btn = buttonFromEvent(ev);
    if (btn) placeMessagesNear(btn);
    showError("");
    showDone("");
    $("content").classList.add("busy");
    setProgress(uiLang === "es" ? "Un momento…" : "Working…");
    try {
      await fn();
    } catch (e) {
      showError(e && e.message ? e.message : String(e));
      if (e && e.stack) log(e.stack);
    } finally {
      setProgress("");
      busy = false;
      $("content").classList.remove("busy");
    }
  };
}

function runSync(fn) {
  return (ev) => {
    const btn = buttonFromEvent(ev);
    if (!busy && btn) {
      placeMessagesNear(btn);
      showDone("");
    }
    showError("");
    try {
      fn();
    } catch (e) {
      showError(e.message || String(e));
    }
  };
}

// ---------------------------------------------------------------- Presets & parameters

let presets = null;

function loadPresets() {
  const saved = readStorage(STORAGE_PRESETS, null);
  if (saved && Array.isArray(saved.list) && saved.list.length > 0) {
    presets = saved;
    for (const p of presets.list) p.params = Object.assign({}, DEFAULT_PARAMS, p.params);
    if (!presets.list.some((p) => p.id === presets.active)) presets.active = presets.list[0].id;
  } else {
    presets = {
      active: "default",
      list: [{ id: "default", name: "Default", params: Object.assign({}, DEFAULT_PARAMS) }],
    };
    savePresets();
  }
}

function savePresets() {
  writeStorage(STORAGE_PRESETS, presets);
}

function activePreset() {
  return presets.list.find((p) => p.id === presets.active);
}

function renderPresets() {
  const sel = $("presetSelect");
  sel.innerHTML = "";
  for (const p of presets.list) {
    const op = document.createElement("option");
    op.value = p.id;
    op.textContent = p.name;
    sel.appendChild(op);
  }
  sel.value = presets.active;
}

function displayParams(p) {
  for (const k of Object.keys(DEFAULT_PARAMS)) {
    $(k).value = MS_KEYS.indexOf(k) >= 0 ? String(Math.round(p[k] * 1000)) : String(p[k]);
  }
  updatePresetDirtyState();
}

function readRawInputs() {
  const p = {};
  for (const k of Object.keys(DEFAULT_PARAMS)) {
    const v = parseFloat(String($(k).value).replace(",", "."));
    if (!isFinite(v)) return null;
    p[k] = MS_KEYS.indexOf(k) >= 0 ? v / 1000 : v;
  }
  return p;
}

function updatePresetDirtyState() {
  const cur = readRawInputs();
  const saved = activePreset().params;
  const dirty = !cur || Object.keys(DEFAULT_PARAMS).some((k) => Math.abs(cur[k] - saved[k]) > 1e-9);
  $("presetState").textContent = dirty ? tr("unsavedChanges") : "";
}

function readValidatedParams() {
  const p = readRawInputs();
  if (!p) {
    const bad = Object.keys(DEFAULT_PARAMS).find((k) => !isFinite(parseFloat(String($(k).value).replace(",", "."))));
    throw new Error((uiLang === "es" ? "Valor inválido en \"" : "Invalid number in \"") + tr(bad) + "\": " + $(bad).value);
  }
  if (p.thresholdDb > 0) {
    throw new Error(uiLang === "es" ? "El umbral debe ser negativo (p. ej. -30)." : "Threshold must be negative (e.g. -30).");
  }
  for (const k of MS_KEYS) {
    if (p[k] < 0) {
      throw new Error("\"" + tr(k) + (uiLang === "es" ? "\" no puede ser negativo." : "\" cannot be negative."));
    }
  }
  return p;
}

function readNewPresetName() {
  const name = String($("presetName").value).trim();
  if (!name) throw new Error(uiLang === "es" ? "Escribe un nombre para el modo." : "Enter a preset name.");
  if (presets.list.some((p) => p.name.toLowerCase() === name.toLowerCase() && p.id !== presets.active)) {
    throw new Error((uiLang === "es" ? "Ya existe un modo llamado \"" : "A preset named \"") + name + "\" already exists.");
  }
  return name;
}

function selectPreset() {
  presets.active = $("presetSelect").value;
  savePresets();
  displayParams(activePreset().params);
  log("Preset: " + activePreset().name);
}

function createPreset() {
  const name = readNewPresetName();
  if (presets.list.some((p) => p.name.toLowerCase() === name.toLowerCase())) {
    throw new Error((uiLang === "es" ? "Ya existe un modo llamado \"" : "A preset named \"") + name + "\".");
  }
  const p = { id: "p" + Date.now(), name, params: readValidatedParams() };
  presets.list.push(p);
  presets.active = p.id;
  savePresets();
  renderPresets();
  $("presetName").value = "";
  updatePresetDirtyState();
  log("Created preset: " + name);
}

function renamePreset() {
  const name = readNewPresetName();
  const p = activePreset();
  log("Renamed preset \"" + p.name + "\" -> \"" + name + "\"");
  p.name = name;
  savePresets();
  renderPresets();
  $("presetName").value = "";
}

function deletePreset() {
  if (presets.list.length === 1) {
    throw new Error(uiLang === "es" ? "No puedes eliminar el único modo." : "Cannot delete the last remaining preset.");
  }
  const p = activePreset();
  presets.list = presets.list.filter((x) => x.id !== p.id);
  presets.active = presets.list[0].id;
  savePresets();
  renderPresets();
  displayParams(activePreset().params);
  log("Deleted preset: " + p.name);
}

function saveToCurrentPreset() {
  const p = activePreset();
  p.params = readValidatedParams();
  savePresets();
  updatePresetDirtyState();
  log("Saved parameters to preset \"" + p.name + "\"");
}

// ---------------------------------------------------------------- Engine communication

function updateWhisperUI(whisper) {
  whisperAvailable = !!(whisper && whisper.available);
  const chk = $("protectWords");
  const lbl = $("protectWordsLabel");
  const autoBtn = $("btnAutoThreshold");
  const hint = $("whisperHint");

  if (!whisperAvailable) {
    chk.checked = false;
    chk.disabled = true;
    lbl.classList.add("disabled");
    autoBtn.classList.add("disabled");
    hint.textContent = tr("whisperMissingHint");
    setVisible("whisperHint", true);
  } else {
    chk.disabled = false;
    chk.checked = readStorage("quietcut.protectWords", true);
    lbl.classList.remove("disabled");
    autoBtn.classList.remove("disabled");
    const tpl = whisper.modelDownloaded ? tr("whisperReadyHint") : tr("whisperDownloadHint");
    hint.textContent = tpl.replace("{device}", whisper.device || "local");
    setVisible("whisperHint", true);
  }
}

async function checkEngine() {
  const badge = $("engineStatus");
  try {
    const r = await fetch(ENGINE_URL + "/health");
    const d = await r.json();
    if (!d.ffmpeg) {
      badge.textContent = tr("engineNoFfmpeg");
      badge.className = "err";
      return uiLang === "es"
        ? "El motor (v" + d.engine + ") no encuentra FFmpeg. Ejecuta el instalador de QuietCut otra vez."
        : "QuietCut Engine (v" + d.engine + ") could not find FFmpeg. Re-run the QuietCut installer.";
    }
    badge.textContent = tr("engineReady") + " " + d.engine;
    badge.className = "ok";
    if (d.whisper) updateWhisperUI(d.whisper);
    return null;
  } catch (_e) {
    badge.textContent = tr("engineOff");
    badge.className = "err";
    return uiLang === "es"
      ? "El motor de QuietCut no responde. Abre start-engine (o activa el inicio automático con install)."
      : "QuietCut Engine is not running. Launch start-engine (or enable autostart via install).";
  }
}

const LONG_ROUTES = ["/silences", "/silences/auto"];

async function postEngine(route, body) {
  let response;
  const poll = LONG_ROUTES.indexOf(route) >= 0 ? setInterval(pollEngineProgress, 700) : null;
  try {
    response = await fetch(ENGINE_URL + route, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (_e) {
    await checkEngine();
    throw new Error(
      uiLang === "es"
        ? "No se pudo conectar con el motor de QuietCut. Abre start-engine y deja su ventana abierta."
        : "Could not connect to QuietCut Engine. Launch start-engine and keep it running."
    );
  } finally {
    if (poll) {
      clearInterval(poll);
      engineProgress = null;
      renderProgress();
    }
  }
  const data = await response.json();
  if (!data.ok) throw new Error(data.error || "Engine error.");
  return data;
}

// ---------------------------------------------------------------- Premiere timeline reading

function executeTx(project, label, buildActions) {
  let ok = false;
  let err = null;
  project.lockedAccess(() => {
    try {
      ok = project.executeTransaction((compound) => {
        for (const a of buildActions()) compound.addAction(a);
      }, label);
    } catch (e) {
      err = e;
    }
  });
  if (err) throw err;
  if (!ok) throw new Error("Premiere rejected operation \"" + label + "\".");
}

async function getActiveProject() {
  const project = await ppro.Project.getActiveProject();
  if (!project) throw new Error(uiLang === "es" ? "No hay proyecto abierto." : "No project is open in Premiere.");
  return project;
}

async function findSequenceByGuid(project, guid) {
  const all = (await project.getSequences()) || [];
  return all.find((s) => String(s.guid) === guid) || null;
}

async function getTrackClips(track) {
  const CLIP = ppro.Constants.TrackItemType.CLIP;
  return (await track.getTrackItems(CLIP, false)) || [];
}

async function describeClipParallel(item, type, trackIndex, idx) {
  const sourcePromise = (async () => {
    let projectItem = null;
    try {
      projectItem = await item.getProjectItem();
      const clip = projectItem ? ppro.ClipProjectItem.cast(projectItem) : null;
      return { projectItem, file: clip ? (await clip.getMediaFilePath()) || null : null };
    } catch (_e) {
      return { projectItem, file: null };
    }
  })();
  const speedPromise = (async () => {
    try {
      return await item.getSpeed();
    } catch (_e) {
      return 1;
    }
  })();
  const [src, speed, name, start, end, inPoint] = await Promise.all([
    sourcePromise, speedPromise, item.getName(), item.getStartTime(), item.getEndTime(), item.getInPoint(),
  ]);
  return {
    data: {
      id: (type === "video" ? "v" : "a") + trackIndex + "-" + idx,
      type,
      track: trackIndex,
      file: src.file,
      name,
      start: start.ticks,
      end: end.ticks,
      inPoint: inPoint.ticks,
      speed,
    },
    projectItem: src.projectItem,
  };
}

async function describeClipSequential(item, type, trackIndex, idx) {
  let file = null;
  let projectItem = null;
  try {
    projectItem = await item.getProjectItem();
    const clip = projectItem ? ppro.ClipProjectItem.cast(projectItem) : null;
    file = clip ? (await clip.getMediaFilePath()) || null : null;
  } catch (_e) {
    file = null;
  }
  let speed = 1;
  try {
    speed = await item.getSpeed();
  } catch (_e) {
    /* default 1 */
  }
  return {
    data: {
      id: (type === "video" ? "v" : "a") + trackIndex + "-" + idx,
      type,
      track: trackIndex,
      file,
      name: await item.getName(),
      start: (await item.getStartTime()).ticks,
      end: (await item.getEndTime()).ticks,
      inPoint: (await item.getInPoint()).ticks,
      speed,
    },
    projectItem,
  };
}

const BATCH_CONCURRENCY = 12;
async function mapInBatches(items, fn) {
  const out = [];
  for (let i = 0; i < items.length; i += BATCH_CONCURRENCY) {
    const batch = await Promise.all(
      items.slice(i, i + BATCH_CONCURRENCY).map((x) => fn(x).then((v) => ({ v }), (e) => ({ e })))
    );
    const failed = batch.find((r) => r.e);
    if (failed) throw failed.e;
    out.push(...batch.map((r) => r.v));
  }
  return out;
}

let forceSequentialRead = false;

async function readSequence(targetSeq) {
  const project = await getActiveProject();
  const sequence = targetSeq || (await project.getActiveSequence());
  if (!sequence) {
    throw new Error(uiLang === "es" ? "No hay secuencia activa en la línea de tiempo." : "No active sequence. Open a sequence on the timeline.");
  }

  const nV = await sequence.getVideoTrackCount();
  const nA = await sequence.getAudioTrackCount();
  const endT = await sequence.getEndTime();
  const timebase = await sequence.getTimebase();
  const tracksMeta = [];
  for (let i = 0; i < nV; i++) tracksMeta.push({ type: "video", index: i });
  for (let i = 0; i < nA; i++) tracksMeta.push({ type: "audio", index: i });

  const loadedTracks = [];
  for (const t of tracksMeta) {
    const track = t.type === "video" ? await sequence.getVideoTrack(t.index) : await sequence.getAudioTrack(t.index);
    loadedTracks.push({ type: t.type, index: t.index, track, items: await getTrackClips(track) });
  }

  const flat = [];
  for (const t of loadedTracks) {
    t.items.forEach((item, k) => flat.push({ item, type: t.type, track: t.index, k }));
  }

  let described;
  if (!forceSequentialRead) {
    try {
      described = await mapInBatches(flat, (x) => describeClipParallel(x.item, x.type, x.track, x.k));
    } catch (e) {
      forceSequentialRead = true;
      log("WARN: parallel clip read failed (" + (e.message || e) + "); falling back to sequential read.");
      await new Promise((r) => setTimeout(r, 300));
    }
  }
  if (!described) {
    described = [];
    for (const x of flat) described.push(await describeClipSequential(x.item, x.type, x.track, x.k));
  }

  const clips = [];
  const itemMap = {};
  for (const d of described) {
    clips.push(d.data);
    itemMap[d.data.id] = d.projectItem;
  }
  const audioTrackNames = loadedTracks
    .filter((t) => t.type === "audio")
    .map((t) => ({ index: t.index, name: t.track.name, clips: t.items.length }));
  const seqEnd = endT.ticks;
  const fingerprint =
    sequence.guid + "|" + seqEnd + "|" + clips.map((c) => c.id + ":" + c.start + ":" + c.end + ":" + c.inPoint).join(",");

  return {
    project,
    sequence,
    guid: String(sequence.guid),
    name: sequence.name,
    audioTrackNames,
    itemMap,
    fingerprint,
    items: flat.map((x) => x.item),
    payload: {
      ticksPerFrame: String(timebase),
      sequenceEnd: seqEnd,
      videoTracks: nV,
      audioTracks: nA,
      clips,
    },
  };
}

function renderAudioTracks(audioTrackNames) {
  const saved = readStorage(STORAGE_TRACKS, [0]);
  const box = $("tracksBox");
  box.innerHTML = "";
  for (const t of audioTrackNames) {
    const lbl = document.createElement("label");
    lbl.className = "checkbox";
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.value = String(t.index);
    chk.checked = saved.indexOf(t.index) >= 0;
    lbl.appendChild(chk);
    const span = document.createElement("span");
    span.textContent = t.name + " (" + t.clips + (t.clips === 1 ? " clip)" : " clips)");
    lbl.appendChild(span);
    box.appendChild(lbl);
  }
}

function selectedAudioTracks() {
  const chosen = [];
  for (const c of $("tracksBox").querySelectorAll("input")) {
    if (c.checked) chosen.push(parseInt(c.value, 10));
  }
  if (chosen.length === 0) {
    throw new Error(uiLang === "es" ? "Elige al menos una pista de audio." : "Select at least one audio track for analysis.");
  }
  writeStorage(STORAGE_TRACKS, chosen);
  return chosen;
}

// ---------------------------------------------------------------- Scope & Analyze

let scopeMode = "full"; // "full" | "selection" | "inout"
let previousScope = null;

function setScopeMode(mode) {
  scopeMode = mode;
  $("scopeFull").classList.toggle("active", mode === "full");
  $("scopeSelection").classList.toggle("active", mode === "selection");
  $("scopeInOut").classList.toggle("active", mode === "inout");
  $("scopeInfo").textContent =
    mode === "selection" ? tr("scopeSelHint") : mode === "inout" ? tr("scopeInOutHint") : "";
}

function mergeTickSpans(spans) {
  const out = [];
  for (const [a, b] of spans.slice().sort((x, y) => x[0] - y[0])) {
    if (b <= a) continue;
    if (out.length && a <= out[out.length - 1][1]) out[out.length - 1][1] = Math.max(out[out.length - 1][1], b);
    else out.push([a, b]);
  }
  return out;
}

function formatScopeSummary(spans) {
  if (!spans) return "";
  const total = spans.reduce((s, [a, b]) => s + ticksToSec(b) - ticksToSec(a), 0);
  if (spans.length === 1) {
    return fmtTime(ticksToSec(spans[0][0])) + " → " + fmtTime(ticksToSec(spans[0][1])) + " (" + total.toFixed(1) + "s)";
  }
  return spans.length + (uiLang === "es" ? " tramos (" : " ranges (") + total.toFixed(1) + "s)";
}

async function readScopeSpans(seqRead, prev) {
  if (scopeMode === "full") return null;
  let spans = [];
  if (scopeMode === "selection") {
    const sel = await seqRead.sequence.getSelection();
    const items = sel ? (await sel.getTrackItems()) || [] : [];
    for (const it of items) {
      spans.push([Number((await it.getStartTime()).ticks), Number((await it.getEndTime()).ticks)]);
    }
    spans = mergeTickSpans(spans);
    if (!spans.length) {
      if (prev && prev.mode === "selection" && prev.guid === seqRead.guid && prev.fingerprint === seqRead.fingerprint && prev.spans) {
        return prev.spans;
      }
      throw new Error(
        uiLang === "es"
          ? "No hay clips seleccionados en la línea de tiempo, o cambia «Aplicar a» a «Toda la secuencia»."
          : "No clips selected on the timeline. Select clips or switch 'Apply to' to 'Full sequence'."
      );
    }
  } else {
    const a = Number((await seqRead.sequence.getInPoint()).ticks);
    const b = Number((await seqRead.sequence.getOutPoint()).ticks);
    if (!(b > a)) {
      throw new Error(
        uiLang === "es"
          ? "La secuencia no tiene puntos de Entrada (I) y Salida (O) marcados."
          : "No In (I) and Out (O) range set on the active sequence."
      );
    }
    spans = [[a, b]];
  }
  return spans.map(([a, b]) => [String(a), String(b)]);
}

async function handleReadSequence() {
  currentSeq = await readSequence();
  currentPlan = null;
  setVisible("resultCard", false);
  const n = currentSeq.payload.clips.length;
  $("sequenceLabel").textContent =
    currentSeq.name + " · " + fmtTime(ticksToSec(currentSeq.payload.sequenceEnd)) + " · " + n + " clips";
  renderAudioTracks(currentSeq.audioTrackNames);
  log("Read sequence: \"" + currentSeq.name + "\", " + n + " clips");
}

async function prepareForAnalysis() {
  const engineIssue = await checkEngine();
  if (engineIssue) throw new Error(engineIssue);
  const prevGuid = currentSeq ? currentSeq.guid : null;
  if (currentSeq) selectedAudioTracks();
  currentSeq = await readSequence();
  if (currentSeq.guid !== prevGuid) {
    renderAudioTracks(currentSeq.audioTrackNames);
    $("sequenceLabel").textContent =
      currentSeq.name + " · " + fmtTime(ticksToSec(currentSeq.payload.sequenceEnd)) + " · " + currentSeq.payload.clips.length + " clips";
  }
  const scopeSpans = await readScopeSpans(currentSeq, previousScope);
  currentSeq.payload.scope = scopeSpans;
  previousScope = { mode: scopeMode, guid: currentSeq.guid, fingerprint: currentSeq.fingerprint, spans: scopeSpans };
  if (scopeSpans) {
    $("scopeInfo").textContent = formatScopeSummary(scopeSpans);
  }
  return { tracks: selectedAudioTracks(), params: readValidatedParams() };
}

// ---- Saved cuts ("Save" button on individual cuts)

let savedCuts = [];
let savedForGuid = null;

async function saveCut(a, b) {
  savedCuts.push([String(a), String(b)]);
  log("Saved cut: " + fmtTime(ticksToSec(a)) + " -> " + fmtTime(ticksToSec(b)));
  await handleAnalyze();
}

async function unsaveCut(idx) {
  const [a, b] = savedCuts.splice(idx, 1)[0];
  log("Restored cut: " + fmtTime(ticksToSec(a)) + " -> " + fmtTime(ticksToSec(b)));
  await handleAnalyze();
}

function savedCutsInSeconds() {
  return currentPlan && savedForGuid === currentPlan.sequenceGuid
    ? savedCuts.map(([a, b]) => [ticksToSec(a), ticksToSec(b)]).sort((x, y) => x[0] - y[0])
    : [];
}

function noiseFloorDb() {
  if (!waveData) return -60;
  if (waveData.floor === undefined) {
    const v = waveData.db.filter((x) => x > -100).sort((a, b) => a - b);
    waveData.floor = v.length ? v[Math.floor(v.length * 0.1)] : -60;
  }
  return waveData.floor;
}

function inspectCutAudio(sa, sb) {
  if (!waveData) return null;
  const edge = Math.min(0.04, (sb - sa) / 4);
  const peak = maxDbInRange(sa + edge, sb - edge);
  const thr = parseFloat(String($("thresholdDb").value).replace(",", "."));
  const level = isFinite(thr) && peak >= thr - 3 ? "loud" : peak >= noiseFloorDb() + 10 ? "soft" : "silent";
  return { peak: Math.round(peak), level };
}

async function handleAnalyze() {
  const { tracks, params } = await prepareForAnalysis();
  const protect = whisperAvailable && $("protectWords").checked;
  const tight = $("tightCut").checked;
  const language = $("whisperLang").value || "auto";
  if (whisperAvailable) writeStorage("quietcut.protectWords", protect);
  writeStorage("quietcut.tightCut", tight);

  setProgress(
    protect
      ? uiLang === "es"
        ? "Analizando audio (la primera vez también transcribe con Whisper)…"
        : "Analyzing audio (first run also transcribes with Whisper)…"
      : uiLang === "es"
        ? "Analizando el audio…"
        : "Analyzing audio…"
  );

  if (savedForGuid !== currentSeq.guid) {
    savedCuts = [];
    savedForGuid = currentSeq.guid;
  }

  const reqBody = Object.assign({}, currentSeq.payload, {
    analysisTracks: tracks,
    params,
    protectWords: protect,
    tightCut: tight,
    language,
    saved: savedCuts,
  });
  const t0 = Date.now();
  const res = await postEngine("/silences", reqBody);
  currentPlan = Object.assign(res, {
    fingerprint: currentSeq.fingerprint,
    sequenceGuid: currentSeq.guid,
    scope: currentSeq.payload.scope || null,
  });

  try {
    await loadWaveform(tracks);
  } catch (e) {
    log("WARN: waveform load failed: " + (e.message || e));
  }
  scheduleTimelineMarkers();
  const s = res.summary;
  log(
    "Analysis: " + s.cuts + " cuts, " + s.removedSeconds + "s removed, " + s.placements +
    " placements (" + res.analysisSeconds + "s engine)" +
    (protect ? " · rescued words: " + s.rescuedWords : "") +
    (tight ? " · tight-trimmed: " + (s.tightTrimmedSeconds || 0) + "s" : "")
  );
  renderResult();
  showDone(
    s.cuts > 0
      ? (uiLang === "es"
          ? "✓ Análisis listo: " + s.cuts + " silencios, se quitan " + fmtTime(s.removedSeconds) + " (" + fmtSec1(Date.now() - t0) + ")."
          : "✓ Ready: " + s.cuts + " silences, removing " + fmtTime(s.removedSeconds) + " (" + fmtSec1(Date.now() - t0) + ").")
      : uiLang === "es"
        ? "✓ No hay silencios que cortar con estos parámetros."
        : "✓ No silences to cut with these parameters."
  );
}

async function handleAutoThreshold() {
  if (!whisperAvailable) {
    throw new Error(tr("whisperMissingHint"));
  }
  const { tracks, params } = await prepareForAnalysis();
  const language = $("whisperLang").value || "auto";
  setProgress(
    uiLang === "es"
      ? "Buscando el mejor umbral para este video…"
      : "Finding optimal threshold for this sequence…"
  );
  const r = await postEngine(
    "/silences/auto",
    Object.assign({}, currentSeq.payload, { analysisTracks: tracks, params, language })
  );
  $("thresholdDb").value = String(r.threshold);
  $("protectWords").checked = true;
  writeStorage("quietcut.protectWords", true);
  updatePresetDirtyState();
  log("Auto threshold: " + r.threshold + " dB (~" + r.estimatedSeconds + "s in " + r.cuts + " cuts)");
  await handleAnalyze();
}

function renderResult() {
  const s = currentPlan.summary;
  const pct = s.originalDuration > 0 ? Math.round((s.removedSeconds / s.originalDuration) * 100) : 0;
  $("summaryBox").innerHTML =
    uiLang === "es"
      ? "<b>" + s.cuts + "</b> cortes · se eliminan <b>" + fmtTime(s.removedSeconds) + "</b> (" + pct + "%)<br>" +
        "Duración: " + fmtTime(s.originalDuration) + " → <b>" + fmtTime(s.newDuration) + "</b>"
      : "<b>" + s.cuts + "</b> cuts · removing <b>" + fmtTime(s.removedSeconds) + "</b> (" + pct + "%)<br>" +
        "Duration: " + fmtTime(s.originalDuration) + " → <b>" + fmtTime(s.newDuration) + "</b>";

  $("warningsBox").textContent = (currentPlan.warnings || []).join("\n");
  const hasCuts = s.cuts > 0;
  setVisible("btnApply", hasCuts);

  const list = $("cutList");
  list.innerHTML = "";

  const addRow = (cls, labelText, onJump, btnLabel, onBtn) => {
    const row = document.createElement("div");
    row.className = "cut-item " + cls;
    const txt = document.createElement("span");
    txt.className = "cut-text";
    txt.textContent = labelText;
    txt.addEventListener("click", onJump);
    const btn = document.createElement("div");
    btn.setAttribute("role", "button");
    btn.className = "btn mini save-cut";
    btn.textContent = btnLabel;
    btn.addEventListener("click", runAction(onBtn));
    row.appendChild(txt);
    row.appendChild(btn);
    list.appendChild(row);
  };

  const levelMap = { loud: tr("levelLoud"), soft: tr("levelSoft"), silent: tr("levelSilent") };
  const formatSpan = (sa, sb) => {
    const info = inspectCutAudio(sa, sb);
    return (
      fmtTime(sa) + " → " + fmtTime(sb) + "  (" + (sb - sa).toFixed(2) + "s)" +
      (info ? "  ·  peak " + (info.peak <= -100 ? tr("noAudio") : info.peak + " dB") + "  ·  " + levelMap[info.level] : "")
    );
  };

  savedCutsInSeconds().forEach(([sa, sb]) => {
    const i = savedCuts.findIndex(([a]) => Math.abs(ticksToSec(a) - sa) < 1e-6);
    addRow(
      "saved",
      tr("savedPrefix") + " · " + formatSpan(sa, sb),
      () => jumpPlayhead(savedCuts[i][0], currentPlan.sequenceGuid),
      tr("cutAgainBtn"),
      () => unsaveCut(i)
    );
  });

  let loudCount = 0;
  currentPlan.silences.forEach(([a, b], i) => {
    const sa = ticksToSec(a);
    const sb = ticksToSec(b);
    const info = inspectCutAudio(sa, sb);
    const cls = info ? "level-" + info.level : "";
    if (info && info.level === "loud") loudCount++;
    addRow(cls, (i + 1) + ".  " + formatSpan(sa, sb), () => jumpPlayhead(a, currentPlan.sequenceGuid), tr("saveBtn"), () => saveCut(a, b));
  });

  if (loudCount > 0) {
    $("summaryBox").innerHTML +=
      uiLang === "es"
        ? '<br><span class="cuts-alert">⚠ ' + loudCount + (loudCount === 1 ? " corte tiene" : " cortes tienen") +
          " sonido audible (en ámbar). Escúchalos antes de aplicar.</span>"
        : '<br><span class="cuts-alert">⚠ ' + loudCount + (loudCount === 1 ? " cut contains" : " cuts contain") +
          " audible sound (highlighted in amber). Click to preview before applying.</span>";
  }

  setVisible("resultCard", true);
  setVisible("waveWrap", !!waveData);
  drawWaveform();
  $("waveWheel").scrollTop = WHEEL_MID;
}

// ---------------------------------------------------------------- Interactive waveform

const WAVE_HEIGHT = 157;
const DB_MIN = -70;
const DB_MAX = 0;
const SCALE_MIN = -100;
const SCALE_MAX = 0;
const MIN_DB_SPAN = 6;
const MIN_ZOOM_S = 2;
const VOICE_GAMMA = 0.5;
const COLOR_SPEECH = "#8af5ad";
const COLOR_CUT_SOUND = "rgba(255, 179, 64, 0.6)";
const COLOR_SAVED_SOUND = "rgba(156, 194, 255, 0.65)";
const COLOR_MAP_CUT = "#8f1d24";
const COLOR_OUTSIDE = "#5d6878";
const WHEEL_MID = 157;

let dbRange = { min: DB_MIN, max: DB_MAX };
let waveView = readStorage("quietcut.waveView", "voice") === "db" ? "db" : "voice";
let waveData = null;
let viewSpan = { start: 0, end: 0 };
let dragState = null;
let reanalyzeTimer = null;
let drawnMapKey = "";
let drawnWaveKey = "";
let planSerial = 0;

async function loadWaveform(tracks) {
  const key = currentSeq.fingerprint + "|" + tracks.join(",") + "|" + JSON.stringify(currentSeq.payload.scope || "");
  if (waveData && waveData.key === key) return;
  const r = await postEngine("/waveform", Object.assign({}, currentSeq.payload, { analysisTracks: tracks }));
  waveData = { step: r.step, db: r.db, duration: r.duration, key };
  viewSpan = { start: 0, end: r.duration };
  autoFitDb();
}

function autoFitDb() {
  if (!waveData) return;
  const k0 = Math.floor(viewSpan.start / waveData.step);
  const k1 = Math.ceil(viewSpan.end / waveData.step);
  const v = waveData.db.slice(k0, k1).filter((x) => x > -100).sort((a, b) => a - b);
  if (v.length < 10) return;
  const pct = (p) => v[Math.min(v.length - 1, Math.floor(p * v.length))];
  const thr = parseFloat(String($("thresholdDb").value).replace(",", "."));
  let min = Math.floor(pct(0.05) - 6);
  let max = Math.ceil(pct(0.995) + (waveView === "voice" ? 1 : 3));
  if (isFinite(thr)) {
    min = Math.min(min, thr - 6);
    max = Math.max(max, thr + 6);
  }
  setDbRange(min, Math.min(SCALE_MAX, max));
}

function setDbRange(min, max) {
  const span = Math.min(SCALE_MAX - SCALE_MIN, Math.max(MIN_DB_SPAN, max - min));
  min = Math.max(SCALE_MIN, Math.min(min, SCALE_MAX - span));
  dbRange = { min, max: min + span };
  requestWaveDraw();
}

function cutsInSeconds() {
  return currentPlan ? currentPlan.silences.map(([a, b]) => [ticksToSec(a), ticksToSec(b)]) : [];
}

function outsideScopeInSeconds() {
  if (!currentPlan || !currentPlan.scope || !waveData) return [];
  const out = [];
  let cursor = 0;
  for (const [a, b] of currentPlan.scope.map(([x, y]) => [ticksToSec(x), ticksToSec(y)])) {
    if (a > cursor) out.push([cursor, a]);
    cursor = Math.max(cursor, b);
  }
  if (cursor < waveData.duration - 0.001) out.push([cursor, waveData.duration]);
  return out;
}

function inSpanList(spans, t) {
  let lo = 0;
  let hi = spans.length - 1;
  while (lo <= hi) {
    const m = (lo + hi) >> 1;
    if (t < spans[m][0]) hi = m - 1;
    else if (t >= spans[m][1]) lo = m + 1;
    else return true;
  }
  return false;
}

function maxDbInRange(t0, t1) {
  const k0 = Math.max(0, Math.floor(t0 / waveData.step));
  const k1 = Math.min(waveData.db.length, Math.max(k0 + 1, Math.ceil(t1 / waveData.step)));
  let m = -100;
  for (let k = k0; k < k1; k++) if (waveData.db[k] > m) m = waveData.db[k];
  return m;
}

function heightFractionForDb(db) {
  if (waveView === "db") {
    return (Math.min(dbRange.max, Math.max(dbRange.min, db)) - dbRange.min) / (dbRange.max - dbRange.min);
  }
  return Math.pow(10, (Math.min(0, db - dbRange.max) * VOICE_GAMMA) / 20);
}

function yForDb(db) {
  return WAVE_HEIGHT - heightFractionForDb(db) * WAVE_HEIGHT;
}

function dbForY(y) {
  const f = 1 - Math.min(WAVE_HEIGHT, Math.max(0, y)) / WAVE_HEIGHT;
  if (waveView === "db") return dbRange.min + f * (dbRange.max - dbRange.min);
  return f <= 0.001 ? SCALE_MIN : Math.max(SCALE_MIN, dbRange.max + (20 * Math.log10(f)) / VOICE_GAMMA);
}

function columnPeak(t0, t1, cuts, cursorState) {
  const k0 = Math.max(0, Math.floor(t0 / waveData.step));
  const k1 = Math.min(waveData.db.length, Math.max(k0 + 1, Math.ceil(t1 / waveData.step)));
  let speechPeak = -100, cutPeak = -100, nSpeech = 0, nCut = 0, i = cursorState.i;
  for (let k = k0; k < k1; k++) {
    const t = (k + 0.5) * waveData.step;
    while (i < cuts.length && cuts[i][1] <= t) i++;
    const d = waveData.db[k];
    if (i < cuts.length && t >= cuts[i][0]) {
      nCut++;
      if (d > cutPeak) cutPeak = d;
    } else {
      nSpeech++;
      if (d > speechPeak) speechPeak = d;
    }
  }
  cursorState.i = i;
  return nCut > nSpeech ? { isCut: true, db: cutPeak } : { isCut: false, db: speechPeak };
}

function poolDivs(parent, count) {
  while (parent.children.length < count) parent.appendChild(document.createElement("div"));
  const prev = parent._visibleCount === undefined ? parent.children.length : parent._visibleCount;
  for (let i = Math.min(count, prev); i < Math.max(count, prev); i++) {
    parent.children[i].style.display = i < count ? "block" : "none";
  }
  parent._visibleCount = count;
  return parent.children;
}

function fmtRulerClock(t, step) {
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return String(m).padStart(2, "0") + ":" + (step < 1 ? s.toFixed(1).padStart(4, "0") : String(Math.floor(s)).padStart(2, "0"));
}

function currentZoomLevel() {
  const dur = waveData.duration;
  if (dur <= MIN_ZOOM_S) return 0;
  return Math.max(0, Math.min(1, Math.log(dur / (viewSpan.end - viewSpan.start)) / Math.log(dur / MIN_ZOOM_S)));
}

function setZoomLevel(z) {
  const dur = waveData.duration;
  const span = dur * Math.pow(MIN_ZOOM_S / dur, Math.max(0, Math.min(1, z)));
  const center = playheadSec !== null && playheadSec >= viewSpan.start && playheadSec <= viewSpan.end
    ? playheadSec
    : (viewSpan.start + viewSpan.end) / 2;
  setViewSpan(center - span / 2, center + span / 2);
}

function drawWaveform() {
  if (!waveData || !currentPlan) return;
  const W = $("waveArea").clientWidth || 300;
  if (!currentPlan._serial) currentPlan._serial = ++planSerial;
  const sig = [
    W, $("waveMap").clientWidth, $("waveZoomTrack").clientWidth, viewSpan.start, viewSpan.end,
    waveData.key, currentPlan._serial, currentPlan.silences.length, JSON.stringify(currentPlan.scope || 0),
    savedCuts.length, $("thresholdDb").value, dbRange.min, dbRange.max, waveView, uiLang,
  ].join("|");
  if (sig === drawnWaveKey) {
    drawPlayhead();
    return;
  }
  drawnWaveKey = sig;

  const dur = waveData.duration;
  const span = Math.max(0.001, viewSpan.end - viewSpan.start);
  const cuts = cutsInSeconds();
  const outside = outsideScopeInSeconds();
  const saved = savedCutsInSeconds();

  const renderStrips = (containerId, intervals) => {
    const vis = intervals.filter(([a, b]) => b > viewSpan.start && a < viewSpan.end);
    const nodes = poolDivs($(containerId), vis.length);
    vis.forEach(([a, b], i) => {
      const x0 = ((Math.max(a, viewSpan.start) - viewSpan.start) / span) * W;
      const x1 = ((Math.min(b, viewSpan.end) - viewSpan.start) / span) * W;
      setStyle(nodes[i], "left", x0 + "px");
      setStyle(nodes[i], "width", Math.max(1, x1 - x0) + "px");
    });
    return { vis, nodes };
  };

  renderStrips("waveCuts", cuts);
  const laneCuts = renderStrips("waveLaneCuts", cuts);
  renderStrips("waveSaved", saved);
  renderStrips("waveLaneSaved", saved);
  renderStrips("waveOutside", outside);
  setVisible("legendSaved", saved.length > 0);
  setVisible("legendOutside", outside.length > 0);

  laneCuts.vis.forEach(([a, b], i) => {
    const info = inspectCutAudio(a, b);
    setStyle(laneCuts.nodes[i], "backgroundColor", info && info.level === "loud" ? "#ffb340" : "#ff3b3b");
  });

  const tagged = cuts
    .map((c) => [c[0], c[1], "cut"])
    .concat(saved.map((c) => [c[0], c[1], "saved"]))
    .filter(([a, b]) => b > viewSpan.start && a < viewSpan.end && ((Math.min(b, viewSpan.end) - Math.max(a, viewSpan.start)) / span) * W >= 20);
  const tagNodes = poolDivs($("waveTags"), tagged.length);
  tagged.forEach(([a, b, kind], i) => {
    const info = inspectCutAudio(a, b);
    const x0 = ((Math.max(a, viewSpan.start) - viewSpan.start) / span) * W;
    const x1 = ((Math.min(b, viewSpan.end) - viewSpan.start) / span) * W;
    const el = tagNodes[i];
    el.className = "tag " + kind + (info ? " " + info.level : "");
    setStyle(el, "left", (x0 + 2) + "px");
    setStyle(el, "width", Math.max(0, x1 - x0 - 4) + "px");
    const width = x1 - x0;
    setText(
      el,
      !info
        ? ""
        : info.peak <= -100
          ? width >= 50 ? tr("noAudio") : "–"
          : (info.level === "loud" && width >= 56 ? "⚠ " : "") + info.peak + (width >= 44 ? " dB" : "")
    );
  });

  const nCol = Math.max(40, Math.floor(W / 4));
  const colW = W / nCol;
  const bars = poolDivs($("waveBars"), nCol);
  const colState = { i: 0 };
  for (let i = 0; i < nCol; i++) {
    const t0 = viewSpan.start + (i / nCol) * span;
    const t1 = t0 + span / nCol;
    const col = columnPeak(t0, t1, cuts, colState);
    const bar = bars[i];
    setStyle(bar, "left", i * colW + "px");
    setStyle(bar, "width", Math.max(1, colW - 1) + "px");
    const mid = (t0 + t1) / 2;
    const isOut = inSpanList(outside, mid);
    const isSav = !isOut && inSpanList(saved, mid);
    if (!isOut && (col.isCut || isSav)) {
      const db = isSav ? maxDbInRange(t0, t1) : col.db;
      const floor = noiseFloorDb() - 2;
      const f = db <= -100 ? 0 : Math.max(0, Math.min(1, (db - floor) / Math.max(6, dbRange.max - floor)));
      const h = 2 + f * WAVE_HEIGHT * 0.55;
      setStyle(bar, "top", WAVE_HEIGHT - 13 - h + "px");
      setStyle(bar, "height", h + "px");
      setStyle(bar, "backgroundColor", isSav ? COLOR_SAVED_SOUND : COLOR_CUT_SOUND);
      continue;
    }
    const y = yForDb(col.db);
    setStyle(bar, "top", y + "px");
    setStyle(bar, "height", Math.max(0, WAVE_HEIGHT - y) + "px");
    setStyle(bar, "backgroundColor", isOut ? COLOR_OUTSIDE : COLOR_SPEECH);
  }

  const steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];
  const step = steps.find((p) => span / p <= 6) || 600;
  const ticks = [];
  for (let t = Math.ceil(viewSpan.start / step) * step; t <= viewSpan.end; t += step) ticks.push(t);
  const rulerNodes = poolDivs($("waveRuler"), ticks.length);
  ticks.forEach((t, i) => {
    setStyle(rulerNodes[i], "left", ((t - viewSpan.start) / span) * W + "px");
    setText(rulerNodes[i], fmtRulerClock(t, step));
  });

  const dbHeight = dbRange.max - dbRange.min;
  const levels = [];
  if (waveView === "db") {
    const dbStep = [1, 2, 3, 5, 10, 20].find((p) => dbHeight / p <= 4) || 20;
    for (let d = Math.ceil(dbRange.min / dbStep) * dbStep; d <= dbRange.max; d += dbStep) {
      if (d > dbRange.min + dbHeight * 0.04 && d < dbRange.max - dbHeight * 0.02) levels.push(d);
    }
  } else {
    let lastY = -100;
    for (const d of [-6, -12, -18, -24, -30, -40]) {
      const y = yForDb(d);
      if (d < dbRange.max - 1 && y > 12 && y < WAVE_HEIGHT - 34 && y - lastY >= 22) {
        levels.push(d);
        lastY = y;
      }
    }
  }
  const scaleNodes = poolDivs($("waveScale"), levels.length);
  levels.forEach((d, i) => {
    setStyle(scaleNodes[i], "top", yForDb(d) + "px");
    setHtml(scaleNodes[i], "<span>" + d + " dB</span>");
  });

  const thr = parseFloat(String($("thresholdDb").value).replace(",", "."));
  if (isFinite(thr)) {
    const out = thr < dbRange.min || thr > dbRange.max;
    setStyle($("waveThreshold"), "top", yForDb(thr) + "px");
    setText($("waveThresholdText"), tr("thresholdLabel") + " " + thr + " dB" + (out ? tr("outOfView") : ""));
  }

  const trackW = $("waveZoomTrack").clientWidth || 74;
  const z = currentZoomLevel();
  setStyle($("waveZoomThumb"), "left", z * (trackW - 12) + "px");
  setStyle($("waveZoomFill"), "width", z * (trackW - 12) + 6 + "px");

  const mapEl = $("waveMap");
  const Wm = mapEl.clientWidth || W;
  const nM = Math.max(40, Math.floor(Wm / 2));
  const mapKey =
    waveData.key + "|" + Wm + "|" + currentPlan.silences.length + "|" + (currentPlan.silences[0] || "") + "|" +
    currentPlan.summary.removedSeconds + "|" + waveView + "|" + dbRange.max;
  const mapBars = mapKey === drawnMapKey ? [] : poolDivs($("waveMapBars"), nM);
  drawnMapKey = mapKey;
  const mapState = { i: 0 };
  for (let i = 0; i < mapBars.length && i < nM; i++) {
    const t0 = (i / nM) * dur;
    const t1 = t0 + dur / nM;
    const col = columnPeak(t0, t1, cuts, mapState);
    const bar = mapBars[i];
    setStyle(bar, "left", (i / nM) * Wm + "px");
    const block = inSpanList(outside, (t0 + t1) / 2) ? "#2b3340" : col.isCut ? COLOR_MAP_CUT : null;
    const h = block
      ? 36
      : Math.max(1, (waveView === "db" ? (Math.max(DB_MIN, col.db) - DB_MIN) / (DB_MAX - DB_MIN) : heightFractionForDb(col.db)) * 34);
    setStyle(bar, "width", (block ? Wm / nM + 0.5 : Math.max(1, Wm / nM - 0.5)) + "px");
    setStyle(bar, "top", 36 - h + "px");
    setStyle(bar, "height", h + "px");
    setStyle(bar, "backgroundColor", block || COLOR_SPEECH);
  }
  const win = $("waveWindow");
  setStyle(win, "left", (viewSpan.start / dur) * Wm + "px");
  setStyle(win, "width", Math.max(8, ((viewSpan.end - viewSpan.start) / dur) * Wm) + "px");
  setText($("waveDuration"), fmtRulerClock(dur, 1));
  drawPlayhead();
}

// ---- Playhead scrubbing & adaptive watcher

let playheadSec = null;
let drawnPlayheadKey = "";
let scrubSeq = null;
let sendingPlayhead = false;
let pendingPlayhead = null;
let playheadPauseUntil = 0;

function drawPlayhead() {
  const key = playheadSec + "|" + viewSpan.start + "|" + viewSpan.end + "|" + !!waveData;
  if (key === drawnPlayheadKey) return;
  drawnPlayheadKey = key;
  const vis = playheadSec !== null && waveData && currentPlan;
  setVisible("wavePlayhead", !!vis && playheadSec >= viewSpan.start && playheadSec <= viewSpan.end);
  setVisible("waveMapPlayhead", !!vis);
  if (!vis) return;
  const W = $("waveArea").clientWidth || 300;
  setStyle($("wavePlayhead"), "left", ((playheadSec - viewSpan.start) / (viewSpan.end - viewSpan.start)) * W - 1 + "px");
  const Wm = $("waveMap").clientWidth || W;
  setStyle($("waveMapPlayhead"), "left", (playheadSec / waveData.duration) * Wm - 1 + "px");
}

async function beginPlayheadScrub(t) {
  movePlayheadTo(t);
  const guid = currentPlan.sequenceGuid;
  if (scrubSeq && watched.guid === guid && watched.seq === scrubSeq && Date.now() - watched.checkedAt < 1500) {
    flushPlayheadToPremiere();
    return;
  }
  scrubSeq = null;
  try {
    let seq = watched.guid === guid && watched.seq && Date.now() - watched.checkedAt < 1500 ? watched.seq : null;
    if (!seq) {
      const project = await getActiveProject();
      const active = await project.getActiveSequence();
      if (active && String(active.guid) === guid) seq = active;
      else {
        seq = await findSequenceByGuid(project, guid);
        if (!seq) throw new Error("Analyzed sequence not found.");
        await project.setActiveSequence(seq);
      }
      watched = { guid, seq, checkedAt: Date.now() };
    }
    scrubSeq = seq;
    if (pendingPlayhead === null) pendingPlayhead = playheadSec;
    flushPlayheadToPremiere();
  } catch (e) {
    showError("Could not move playhead: " + (e.message || e));
  }
}

function movePlayheadTo(t) {
  if (!waveData) return;
  playheadPauseUntil = Date.now() + 700;
  playheadSec = Math.max(0, Math.min(waveData.duration, t));
  drawPlayhead();
  pendingPlayhead = playheadSec;
  flushPlayheadToPremiere();
}

async function flushPlayheadToPremiere() {
  if (sendingPlayhead || !scrubSeq || pendingPlayhead === null) return;
  sendingPlayhead = true;
  const t = pendingPlayhead;
  pendingPlayhead = null;
  try {
    await scrubSeq.setPlayerPosition(ppro.TickTime.createWithTicks(String(Math.round(t * TICKS_PER_SECOND))));
  } catch (e) {
    log("WARN: Premiere did not move playhead: " + (e.message || e));
  } finally {
    sendingPlayhead = false;
    if (pendingPlayhead !== null) flushPlayheadToPremiere();
  }
}

function setViewSpan(start, end) {
  const dur = waveData.duration;
  const span = Math.min(dur, Math.max(MIN_ZOOM_S, end - start));
  start = Math.max(0, Math.min(start, dur - span));
  viewSpan = { start, end: start + span };
  requestWaveDraw();
}

let pendingDraw = null;
function requestWaveDraw() {
  if (pendingDraw) return;
  pendingDraw = setTimeout(() => {
    pendingDraw = null;
    drawWaveform();
  }, 16);
}

function zoomBy(factor, center) {
  if (!waveData) return;
  const c = center === undefined ? (viewSpan.start + viewSpan.end) / 2 : center;
  const span = (viewSpan.end - viewSpan.start) * factor;
  const rel = (c - viewSpan.start) / (viewSpan.end - viewSpan.start);
  setViewSpan(c - rel * span, c - rel * span + span);
}

function waveCoords(e) {
  const r = $("waveArea").getBoundingClientRect();
  const x = Math.max(0, Math.min(r.width, e.clientX - r.left));
  return { t: viewSpan.start + (x / r.width) * (viewSpan.end - viewSpan.start), x, y: e.clientY - r.top };
}

function mapTimeAt(e) {
  const r = $("waveMap").getBoundingClientRect();
  return (Math.max(0, Math.min(r.width, e.clientX - r.left)) / r.width) * waveData.duration;
}

function isInsideIds(el, ids) {
  for (let n = el; n; n = n.parentNode) if (n.id && ids.indexOf(n.id) >= 0) return true;
  return false;
}

let modernWheel = false;
let lastWheelAt = 0;
let pointer = { x: 0, y: 0, shift: false, ctrl: false };
let wheelHideTimer = null;

function applyWheelDelta(dy, dx, shift, _ctrl, onMap, ev) {
  const steps = Math.max(-3, Math.min(3, dy / 100));
  if (shift || Math.abs(dx) > Math.abs(dy)) {
    const span = viewSpan.end - viewSpan.start;
    const d = Math.max(-1, Math.min(1, (shift ? dy : dx) / 100)) * span * 0.2;
    setViewSpan(viewSpan.start + d, viewSpan.end + d);
  } else if (dy) {
    zoomBy(Math.pow(1.35, steps), onMap ? mapTimeAt(ev) : waveCoords(ev).t);
  }
}

function handleWaveWheel(e) {
  if (!waveData) return;
  if (e.type === "wheel") modernWheel = true;
  else if (modernWheel) return;
  if (e.preventDefault) e.preventDefault();
  if (e.stopPropagation) e.stopPropagation();
  lastWheelAt = Date.now();
  const dy = e.type === "wheel" ? e.deltaY * (e.deltaMode === 1 ? 33 : 1) : -(e.wheelDelta || 0) / 1.2;
  const dx = e.type === "wheel" ? e.deltaX || 0 : 0;
  applyWheelDelta(dy, dx, e.shiftKey, e.ctrlKey || e.metaKey, isInsideIds(e.target, ["waveMap"]), e);
}

function pointerOverWave() {
  const r = $("wave").getBoundingClientRect();
  return pointer.x >= r.left && pointer.x <= r.right && pointer.y >= r.top && pointer.y <= r.bottom;
}

function activateWheelLayer() {
  const layer = $("waveWheel");
  if (!layer.classList.contains("active")) {
    layer.classList.add("active");
    layer.scrollTop = WHEEL_MID;
  }
  clearTimeout(wheelHideTimer);
  wheelHideTimer = setTimeout(function hideCheck() {
    if (dragState || pointerOverWave()) {
      wheelHideTimer = setTimeout(hideCheck, 800);
      return;
    }
    layer.classList.remove("active");
  }, 1500);
}

function handleOverlayScroll() {
  const layer = $("waveWheel");
  const d = layer.scrollTop - WHEEL_MID;
  if (Math.abs(d) < 1) return;
  layer.scrollTop = WHEEL_MID;
  activateWheelLayer();
  if (!waveData || Date.now() - lastWheelAt < 80) return;
  applyWheelDelta(d, 0, pointer.shift, pointer.ctrl, false, { clientX: pointer.x, clientY: pointer.y });
}

function scheduleReanalyze() {
  if (!currentPlan) return;
  clearTimeout(reanalyzeTimer);
  reanalyzeTimer = setTimeout(() => {
    if (busy) return;
    placeMessagesNear($("btnAnalyze"));
    $("btnAnalyze").click();
  }, 900);
}

function dragZoomSlider(e) {
  const r = $("waveZoomTrack").getBoundingClientRect();
  setZoomLevel((e.clientX - r.left - 6) / Math.max(1, r.width - 12));
}

function initWaveformInteractions() {
  $("waveZoomIn").addEventListener("click", () => zoomBy(0.5));
  $("waveZoomOut").addEventListener("click", () => zoomBy(2));
  $("waveFit").addEventListener("click", () => {
    if (waveData) setViewSpan(0, waveData.duration);
  });
  $("waveAutoDb").addEventListener("click", autoFitDb);

  const renderViewModeBtn = () => {
    $("waveViewMode").textContent = waveView === "voice" ? tr("viewVoice") : tr("viewDb");
  };
  renderViewModeBtn();
  $("waveViewMode").addEventListener("click", () => {
    waveView = waveView === "voice" ? "db" : "voice";
    writeStorage("quietcut.waveView", waveView);
    renderViewModeBtn();
    autoFitDb();
    requestWaveDraw();
  });

  for (const id of ["wave", "waveMap"]) {
    $(id).addEventListener("wheel", handleWaveWheel, { passive: false });
    $(id).addEventListener("mousewheel", handleWaveWheel, { passive: false });
  }
  $("waveWheel").addEventListener("scroll", handleOverlayScroll);
  $("wave").addEventListener("mousemove", activateWheelLayer);
  $("wave").addEventListener("mouseover", activateWheelLayer);
  $("wave").addEventListener("mouseleave", () => {
    pointer.x = -1e6;
  });
  $("waveWheel").scrollTop = WHEEL_MID;

  document.addEventListener("mousemove", (e) => {
    pointer = { x: e.clientX, y: e.clientY, shift: e.shiftKey, ctrl: e.ctrlKey || e.metaKey };
  });
  document.addEventListener("keydown", (e) => {
    pointer.shift = e.shiftKey;
    pointer.ctrl = e.ctrlKey || e.metaKey;
  });
  document.addEventListener("keyup", (e) => {
    pointer.shift = e.shiftKey;
    pointer.ctrl = e.ctrlKey || e.metaKey;
  });

  $("waveZoomTrack").addEventListener("mousedown", (e) => {
    if (!waveData) return;
    dragState = { mode: "zoom" };
    dragZoomSlider(e);
    e.preventDefault();
    e.stopPropagation();
  });

  $("wave").addEventListener("mousedown", (e) => {
    if (!waveData || isInsideIds(e.target, ["waveControls", "waveZoom"])) return;
    const { t, x, y } = waveCoords(e);
    const thr = parseFloat(String($("thresholdDb").value).replace(",", "."));
    if (y < 0) {
      dragState = { mode: "playhead" };
      beginPlayheadScrub(t);
    } else if (isFinite(thr) && Math.abs(y - yForDb(thr)) <= 7) {
      dragState = { mode: "threshold" };
    } else if (x < 40 && waveView === "db") {
      dragState = { mode: "db", y: e.clientY, min: dbRange.min, max: dbRange.max };
    } else {
      dragState = { mode: "playhead" };
      beginPlayheadScrub(t);
    }
    e.preventDefault();
  });

  let lastReadoutAt = 0;
  $("wave").addEventListener("mousemove", (e) => {
    if (!waveData || dragState || Date.now() - lastReadoutAt < 60) return;
    lastReadoutAt = Date.now();
    const { t } = waveCoords(e);
    const db = maxDbInRange(t - waveData.step / 2, t + waveData.step / 2);
    const stateLabel = inSpanList(outsideScopeInSeconds(), t)
      ? tr("readoutUntouched")
      : inSpanList(cutsInSeconds(), t)
        ? tr("readoutCut")
        : tr("readoutKept");
    $("waveReadout").textContent =
      fmtRulerClock(t, 0.5) + " · " + (db <= -100 ? tr("noAudio") : db + " dB") + " · " + stateLabel;
  });

  $("waveMap").addEventListener("mousedown", (e) => {
    if (!waveData) return;
    const t = mapTimeAt(e);
    if (e.target === $("waveHandleLeft")) dragState = { mode: "left" };
    else if (e.target === $("waveHandleRight")) dragState = { mode: "right" };
    else {
      if (e.target !== $("waveWindow")) {
        const span = viewSpan.end - viewSpan.start;
        setViewSpan(t - span / 2, t + span / 2);
      }
      dragState = { mode: "pan", from: t, start: viewSpan.start, end: viewSpan.end };
    }
    e.preventDefault();
  });

  document.addEventListener("mousemove", (e) => {
    if (!dragState || !waveData) return;
    if (dragState.mode === "threshold") {
      $("thresholdDb").value = String(Math.round(dbForY(waveCoords(e).y)));
      updatePresetDirtyState();
      requestWaveDraw();
    } else if (dragState.mode === "db") {
      const d = ((e.clientY - dragState.y) / WAVE_HEIGHT) * (dragState.max - dragState.min);
      setDbRange(dragState.min + d, dragState.max + d);
    } else if (dragState.mode === "playhead") {
      movePlayheadTo(waveCoords(e).t);
    } else if (dragState.mode === "zoom") {
      dragZoomSlider(e);
    } else if (dragState.mode === "pan") {
      const d = mapTimeAt(e) - dragState.from;
      setViewSpan(dragState.start + d, dragState.end + d);
    } else if (dragState.mode === "left") {
      setViewSpan(Math.min(mapTimeAt(e), viewSpan.end - MIN_ZOOM_S), viewSpan.end);
    } else if (dragState.mode === "right") {
      setViewSpan(viewSpan.start, Math.max(mapTimeAt(e), viewSpan.start + MIN_ZOOM_S));
    }
  });

  document.addEventListener("mouseup", (e) => {
    if (!dragState) return;
    const prev = dragState;
    dragState = null;
    if (prev.mode === "threshold") scheduleReanalyze();
    else if (prev.mode === "playhead") movePlayheadTo(waveCoords(e).t);
  });

  $("thresholdDb").addEventListener("input", () => {
    drawWaveform();
    scheduleReanalyze();
  });

  let resizeTimer = null;
  window.addEventListener("resize", () => {
    if (resizeTimer) return;
    resizeTimer = setTimeout(() => {
      resizeTimer = null;
      drawWaveform();
    }, 150);
  });

  $("followPlayback").checked = readStorage("quietcut.followPlayback", true);
  $("followPlayback").addEventListener("change", () => writeStorage("quietcut.followPlayback", $("followPlayback").checked));
  watchPlayhead();
}

const WATCH_MOVING_MS = 200;
const WATCH_IDLE_MS = 700;
const WATCH_OUTSIDE_MS = 2000;
const PANEL_ACTIVE_MS = 4000;

let watched = { guid: null, seq: null, checkedAt: 0 };
let lastPlayhead = null;
let panelActivityAt = 0;
let watchTimer = null;

function wakeWatcher() {
  const wasIdle = Date.now() - panelActivityAt > PANEL_ACTIVE_MS;
  panelActivityAt = Date.now();
  if (wasIdle && watchTimer) {
    clearTimeout(watchTimer);
    watchTimer = setTimeout(watchPlayhead, 0);
  }
}
for (const ev of ["mousemove", "mousedown", "wheel", "keydown"]) {
  document.addEventListener(ev, wakeWatcher, true);
}

async function resolveWatchedSeq(guid, inPanel) {
  const now = Date.now();
  if (watched.guid === guid && now - watched.checkedAt < (inPanel ? 1500 : 6000)) return watched.seq;
  const project = await ppro.Project.getActiveProject();
  const active = project ? await project.getActiveSequence() : null;
  watched = { guid, seq: active && String(active.guid) === guid ? active : null, checkedAt: now };
  return watched.seq;
}

async function watchPlayhead() {
  watchTimer = null;
  let delay = WATCH_OUTSIDE_MS;
  try {
    const activeWave = !!(waveData && currentPlan && !currentPlan.applied && !$("resultCard").classList.contains("hidden"));
    const inPanel = Date.now() - panelActivityAt < PANEL_ACTIVE_MS;
    if (activeWave && $("followPremiere").checked && !(dragState && dragState.mode === "playhead")) {
      const seq = await resolveWatchedSeq(currentPlan.sequenceGuid, inPanel);
      if (!seq) {
        lastPlayhead = null;
        playheadSec = null;
        drawPlayhead();
      } else {
        const t = (await seq.getPlayerPosition()).seconds;
        const moving = lastPlayhead !== null && Math.abs(t - lastPlayhead) > 0.005;
        lastPlayhead = t;
        if (Date.now() > playheadPauseUntil) {
          playheadSec = t;
          if (moving && $("followPlayback").checked && !dragState && (t < viewSpan.start || t > viewSpan.end)) {
            const span = viewSpan.end - viewSpan.start;
            setViewSpan(t - span * 0.1, t + span * 0.9);
          }
          drawPlayhead();
        }
        delay = !inPanel ? WATCH_OUTSIDE_MS : moving ? WATCH_MOVING_MS : WATCH_IDLE_MS;
      }
    }
  } catch (_e) {
    watched.checkedAt = 0;
  }
  watchTimer = setTimeout(watchPlayhead, delay);
}

async function jumpPlayhead(ticks, guid) {
  try {
    const project = await getActiveProject();
    const seq = await findSequenceByGuid(project, guid);
    if (!seq) throw new Error("Analyzed sequence not found.");
    await project.setActiveSequence(seq);
    await seq.setPlayerPosition(ppro.TickTime.createWithTicks(String(ticks)));
  } catch (e) {
    showError("Could not move playhead: " + (e.message || e));
  }
}

// ---------------------------------------------------------------- Timeline markers, Apply & Undo

async function setSilenceMarkers(project, sequence, silences) {
  const markers = await ppro.Markers.getMarkers(sequence);
  const ours = markers.getMarkers().filter((m) => m.getName() === MARKER_NAME);
  if (ours.length === 0 && silences.length === 0) return;
  executeTx(project, silences.length ? "QuietCut: mark silences" : "QuietCut: clear markers", () =>
    ours
      .map((m) => markers.createRemoveMarkerAction(m))
      .concat(
        silences.map(([a, b]) =>
          markers.createAddMarkerAction(
            MARKER_NAME,
            "Comment",
            ppro.TickTime.createWithTicks(String(a)),
            ppro.TickTime.createWithTicks(String(Number(b) - Number(a))),
            "Silence detected by QuietCut"
          )
        )
      )
  );
}

let pendingMarkersTimer = null;
let appliedMarkersSig = "";

function scheduleTimelineMarkers() {
  clearTimeout(pendingMarkersTimer);
  if (!$("markSequence").checked || !currentPlan || !currentSeq) return;
  const p = currentPlan;
  const s = currentSeq;
  pendingMarkersTimer = setTimeout(async () => {
    if (busy || dragState || p !== currentPlan) {
      if (p === currentPlan) scheduleTimelineMarkers();
      return;
    }
    const sig = p.sequenceGuid + "|" + JSON.stringify(p.silences);
    if (sig === appliedMarkersSig || p.applied) return;
    try {
      await setSilenceMarkers(s.project, s.sequence, p.silences);
      appliedMarkersSig = sig;
    } catch (e) {
      log("WARN: could not place silence markers: " + (e.message || e));
    }
  }, 3000);
}

async function verifyUnchangedSequence(planObj) {
  if (!planObj) throw new Error(uiLang === "es" ? "Primero pulsa Analizar." : "Click Analyze first.");
  setProgress(uiLang === "es" ? "Verificando la secuencia…" : "Checking sequence…");
  const project = await getActiveProject();
  const seq = await findSequenceByGuid(project, planObj.sequenceGuid);
  if (!seq) throw new Error(uiLang === "es" ? "La secuencia analizada ya no existe." : "Analyzed sequence no longer exists.");
  await project.setActiveSequence(seq);
  const fresh = await readSequence();
  if (fresh.fingerprint !== planObj.fingerprint) {
    throw new Error(
      uiLang === "es"
        ? "La secuencia cambió desde el análisis. Pulsa Analizar otra vez."
        : "The sequence changed since analysis. Click Analyze again."
    );
  }
  fresh.payload.scope = planObj.scope || null;
  return fresh;
}

async function cloneSequence(project, sequence, newName) {
  const beforeGuids = new Set(((await project.getSequences()) || []).map((s) => String(s.guid)));
  executeTx(project, "QuietCut: clone sequence", () => [sequence.createCloneAction()]);
  const copy = ((await project.getSequences()) || []).find((s) => !beforeGuids.has(String(s.guid)));
  if (!copy) throw new Error("Premiere failed to clone sequence.");
  const pi = await copy.getProjectItem();
  executeTx(project, "QuietCut: rename backup", () => [pi.createSetNameAction(newName)]);
  return copy;
}

async function allSequenceClips(sequence) {
  const all = [];
  const nV = await sequence.getVideoTrackCount();
  const nA = await sequence.getAudioTrackCount();
  for (let i = 0; i < nV; i++) all.push(...(await getTrackClips(await sequence.getVideoTrack(i))));
  for (let i = 0; i < nA; i++) all.push(...(await getTrackClips(await sequence.getAudioTrack(i))));
  return all;
}

function removeTrackItems(project, sequence, items, label) {
  const editor = ppro.SequenceEditor.getEditor(sequence);
  let err = null;
  ppro.TrackItemSelection.createEmptySelection((sel) => {
    try {
      for (const it of items) sel.addItem(it, false);
      executeTx(project, label, () => [
        editor.createRemoveItemsAction(sel, false, ppro.Constants.MediaType.ANY, false),
      ]);
    } catch (e) {
      err = e;
    }
  });
  if (err) throw err;
}

async function clearSequence(project, sequence, cachedItems) {
  if (cachedItems && cachedItems.length) {
    try {
      removeTrackItems(project, sequence, cachedItems, "QuietCut: clear sequence");
      return;
    } catch (_e) {
      /* re-read clips below */
    }
  }
  const all = await allSequenceClips(sequence);
  if (all.length === 0) return;
  removeTrackItems(project, sequence, all, "QuietCut: clear sequence");
}

async function pasteBatches(project, sequence, itemMap, placements, touchedClips, fastMode) {
  const editor = ppro.SequenceEditor.getEditor(sequence);
  const T = (ticks) => ppro.TickTime.createWithTicks(String(ticks));
  const resolveSource = (g) => {
    const pi = itemMap[g.videoClip || g.audioClip];
    const clip = ppro.ClipProjectItem.cast(pi);
    touchedClips.set(g.file, clip);
    return { pi, clip };
  };
  const rejected = (g) => new Error("Premiere rejected clip placement at " + fmtTime(ticksToSec(g.dest)));

  for (let i = 0; i < placements.length; i += PLACEMENTS_PER_BATCH) {
    const batch = placements.slice(i, i + PLACEMENTS_PER_BATCH);
    setProgress(
      (uiLang === "es" ? "Pegando tramos " : "Placing spans ") +
      (i + 1) + "–" + (i + batch.length) + " / " + placements.length + "…"
    );
    let err = null;
    project.lockedAccess(() => {
      try {
        batch.forEach((g, k) => {
          const src = resolveSource(g);
          if (!fastMode || i + k === 0) {
            const ok1 = project.executeTransaction((c) => {
              c.addAction(src.clip.createSetInOutPointsAction(T(g.inPoint), T(g.outPoint)));
            }, "QuietCut: set clip range");
            if (!ok1) throw rejected(g);
          }
          const next = fastMode ? placements[i + k + 1] : null;
          const ok2 = project.executeTransaction((c) => {
            c.addAction(editor.createOverwriteItemAction(src.pi, T(g.dest), g.videoTrack, g.audioTrack));
            if (next) c.addAction(resolveSource(next).clip.createSetInOutPointsAction(T(next.inPoint), T(next.outPoint)));
          }, "QuietCut: overwrite span");
          if (!ok2) throw rejected(g);
        });
      } catch (e) {
        err = e;
      }
    });
    if (err) throw err;
    await new Promise((r) => setTimeout(r, 0));
  }
}

async function verifyPlacements(sequence, placements) {
  const expected = {};
  const record = (key, d) => {
    (expected[key] = expected[key] || { list: [], deep: false }).list.push(d);
  };
  let expectedEnd = 0;
  for (const g of placements) {
    const d = { dest: Number(g.dest), inPoint: Number(g.inPoint) };
    expectedEnd = Math.max(expectedEnd, d.dest + Number(g.outPoint) - d.inPoint);
    if (g.videoClip) record("v" + g.videoTrack, d);
    if (g.audioClip) record("a" + g.audioTrack, d);
    expected[g.videoClip ? "v" + g.videoTrack : "a" + g.audioTrack].deep = true;
  }
  const tolerance = 0.06 * TICKS_PER_SECOND;
  if (Math.abs(Number((await sequence.getEndTime()).ticks) - expectedEnd) > tolerance) return false;
  for (const key of Object.keys(expected)) {
    const idx = Number(key.slice(1));
    const track = key[0] === "v" ? await sequence.getVideoTrack(idx) : await sequence.getAudioTrack(idx);
    const items = await getTrackClips(track);
    const list = expected[key].list.sort((a, b) => a.dest - b.dest);
    if (items.length !== list.length) return false;
    if (!expected[key].deep) continue;
    const readOne = async (it) => {
      const [a, e] = forceSequentialRead
        ? [await it.getStartTime(), await it.getInPoint()]
        : await Promise.all([it.getStartTime(), it.getInPoint()]);
      return { start: Number(a.ticks), inPoint: Number(e.ticks) };
    };
    const actual = forceSequentialRead ? [] : await mapInBatches(items, readOne);
    if (forceSequentialRead) {
      for (const it of items) actual.push(await readOne(it));
    }
    actual.sort((a, b) => a.start - b.start);
    for (let k = 0; k < list.length; k++) {
      if (Math.abs(actual[k].start - list[k].dest) > tolerance || Math.abs(actual[k].inPoint - list[k].inPoint) > tolerance) {
        return false;
      }
    }
  }
  return true;
}

async function removeExtraUnlinkedMedia(project, sequence, placements) {
  const extraAudio = new Set(placements.filter((g) => g.videoClip && !g.audioClip).map((g) => g.audioTrack));
  const extraVideo = new Set(placements.filter((g) => g.audioClip && !g.videoClip).map((g) => g.videoTrack));
  if (extraAudio.size === 0 && extraVideo.size === 0) return;
  const extras = [];
  const nA = await sequence.getAudioTrackCount();
  const nV = await sequence.getVideoTrackCount();
  for (const i of extraAudio) if (i < nA) extras.push(...(await getTrackClips(await sequence.getAudioTrack(i))));
  for (const i of extraVideo) if (i < nV) extras.push(...(await getTrackClips(await sequence.getVideoTrack(i))));
  if (extras.length === 0) return;
  removeTrackItems(project, sequence, extras, "QuietCut: remove unused source stream");
}

async function applyPlacements(project, sequence, itemMap, placements) {
  const touched = new Map();
  try {
    let fast = placements.length > 2 && readStorage(STORAGE_FAST_PASTE, "yes") !== "no";
    if (fast) {
      let ok = false;
      try {
        await pasteBatches(project, sequence, itemMap, placements, touched, true);
        setProgress(uiLang === "es" ? "Verificando los cortes…" : "Verifying timeline cuts…");
        ok = await verifyPlacements(sequence, placements);
      } catch (e) {
        log("WARN: fast placement failed: " + (e.message || e));
      }
      if (!ok) {
        writeStorage(STORAGE_FAST_PASTE, "no");
        log("WARN: fast placement verification failed; retrying with safe two-step placement.");
        await clearSequence(project, sequence);
        fast = false;
      }
    }
    if (!fast) await pasteBatches(project, sequence, itemMap, placements, touched, false);
    await removeExtraUnlinkedMedia(project, sequence, placements);
  } finally {
    if (touched.size > 0) {
      try {
        executeTx(project, "QuietCut: clear clip In/Out", () =>
          [...touched.values()].map((c) => c.createClearInOutPointsAction())
        );
      } catch (_e) {
        /* ignore */
      }
    }
  }
}

let backups = readStorage(STORAGE_BACKUPS, []);

function saveBackups() {
  writeStorage(STORAGE_BACKUPS, backups);
  renderUndoBar();
}

function renderUndoBar() {
  setVisible("undoBar", backups.length > 0);
  $("content").classList.toggle("withUndo", backups.length > 0);
  const top = backups[backups.length - 1];
  if (!top) return;
  $("undoText").innerHTML =
    uiLang === "es"
      ? "✓ Aplicado en «<b>" + escapeHtml(top.name) + "</b>»" +
        (top.removedSec ? " (−" + top.removedSec.toFixed(1) + "s)" : "") +
        ". Guardé un respaldo por si quieres deshacerlo."
      : "✓ Applied to \"<b>" + escapeHtml(top.name) + "</b>\"" +
        (top.removedSec ? " (−" + top.removedSec.toFixed(1) + "s)" : "") +
        ". Backup saved in project.";
}

async function restoreFromBackup(project, targetSeq, backupSeq) {
  const read = await readSequence(backupSeq);
  const r = await postEngine("/restore", read.payload);
  await clearSequence(project, targetSeq);
  await applyPlacements(project, targetSeq, read.itemMap, r.placements);
}

async function handleApply() {
  const fresh = await verifyUnchangedSequence(currentPlan);
  const project = fresh.project;
  const prevCount = backups.filter((b) => b.original === fresh.guid).length;
  const t0 = Date.now();
  setProgress(uiLang === "es" ? "Guardando respaldo de la secuencia…" : "Creating sequence backup…");
  const backupName = fresh.name + " (QuietCut backup" + (prevCount ? " " + (prevCount + 1) : "") + ")";
  const backupSeq = await cloneSequence(project, fresh.sequence, backupName);

  try {
    clearTimeout(pendingMarkersTimer);
    appliedMarkersSig = "";
    try {
      await setSilenceMarkers(project, fresh.sequence, []);
    } catch (_e) {
      /* ignore */
    }
    setProgress((uiLang === "es" ? "Actualizando «" : "Updating \"") + fresh.name + "\"…");
    await clearSequence(project, fresh.sequence, fresh.items);
    await applyPlacements(project, fresh.sequence, fresh.itemMap, currentPlan.placements);
  } catch (e) {
    log("ERROR applying cuts: " + (e.message || e) + ". Restoring backup…");
    try {
      await restoreFromBackup(project, fresh.sequence, backupSeq);
      await project.deleteSequence(backupSeq);
    } catch (_e2) {
      log("ERROR: automatic restore failed. Full backup sequence kept as \"" + backupSeq.name + "\".");
    }
    throw e;
  }

  const beforeSec = ticksToSec(fresh.payload.sequenceEnd);
  const afterSec = ticksToSec((await fresh.sequence.getEndTime()).ticks);
  backups.push({
    original: fresh.guid,
    backup: String(backupSeq.guid),
    name: fresh.name,
    removedSec: Math.max(0, beforeSec - afterSec),
  });
  saveBackups();
  currentPlan.applied = true;

  try {
    const active = await project.getActiveSequence();
    if (!active || String(active.guid) !== fresh.guid) {
      await project.openSequence(fresh.sequence);
      await project.setActiveSequence(fresh.sequence);
    }
  } catch (_e) {
    /* non-critical */
  }

  const elapsed = fmtSec1(Date.now() - t0);
  log("Applied cuts to \"" + fresh.name + "\": " + fmtTime(beforeSec) + " -> " + fmtTime(afterSec) + " in " + elapsed);
  showDone(
    uiLang === "es"
      ? "✓ Listo: «" + fresh.name + "» pasó de " + fmtTime(beforeSec) + " a " + fmtTime(afterSec) + " en " + elapsed + "."
      : "✓ Done: \"" + fresh.name + "\" trimmed from " + fmtTime(beforeSec) + " to " + fmtTime(afterSec) + " in " + elapsed + "."
  );
}

async function handleUndo() {
  const top = backups[backups.length - 1];
  if (!top) return;
  const project = await getActiveProject();
  const original = await findSequenceByGuid(project, top.original);
  const backup = await findSequenceByGuid(project, top.backup);
  if (!original || !backup) {
    backups.pop();
    saveBackups();
    throw new Error(
      uiLang === "es"
        ? "No se encontró el respaldo en este proyecto."
        : "Backup sequence was not found in this project."
    );
  }
  setProgress((uiLang === "es" ? "Restaurando «" : "Restoring \"") + top.name + "\"…");
  await restoreFromBackup(project, original, backup);
  await project.deleteSequence(backup);
  backups.pop();
  saveBackups();

  const restored = await readSequence(original);
  if (currentPlan && currentPlan.sequenceGuid === top.original) {
    currentPlan.applied = currentPlan.fingerprint !== restored.fingerprint;
    if (!currentPlan.applied) scheduleTimelineMarkers();
  }
  try {
    await project.openSequence(original);
    await project.setActiveSequence(original);
  } catch (_e) {
    /* ignore */
  }
  showDone(
    uiLang === "es"
      ? "✓ Deshecho: «" + top.name + "» volvió a como estaba."
      : "✓ Restored \"" + top.name + "\" to its original state."
  );
}

async function handleKeep() {
  const project = await getActiveProject();
  let removed = 0;
  for (const b of backups) {
    const seq = await findSequenceByGuid(project, b.backup);
    if (seq) {
      await project.deleteSequence(seq);
      removed++;
    }
  }
  backups = [];
  saveBackups();
  log("Removed " + removed + " backup sequence(s).");
  showDone(
    uiLang === "es"
      ? "✓ Respaldo borrado. Te quedas con el resultado."
      : "✓ Backup sequence removed. Changes kept."
  );
}

async function handleCopyLog() {
  const txt = logLines.join("\n");
  try {
    await navigator.clipboard.setContent({ "text/plain": txt });
  } catch (_e) {
    await navigator.clipboard.writeText(txt);
  }
  log("(log copied)");
}

// ---------------------------------------------------------------- UI language apply & init

function applyTranslations() {
  const map = {
    i18nSubtitle: "subtitle",
    i18nSettingsTitle: "settingsTitle",
    i18nUiLang: "uiLang",
    i18nWhisperLang: "whisperLang",
    i18nShowLog: "showLog",
    i18nLiteMode: "liteMode",
    i18nFollowPremiere: "followPremiere",
    i18nMarkSequence: "markSequence",
    i18nSeqTitle: "seqTitle",
    btnRead: "btnRead",
    i18nApplyTo: "applyTo",
    scopeFull: "scopeFull",
    scopeSelection: "scopeSelection",
    scopeInOut: "scopeInOut",
    i18nTracksNote: "tracksNote",
    i18nPresetTitle: "presetTitle",
    btnSavePreset: "btnSavePreset",
    btnResetPreset: "btnResetPreset",
    btnCreatePreset: "btnCreatePreset",
    btnRenamePreset: "btnRenamePreset",
    btnDeletePreset: "btnDeletePreset",
    i18nParamsTitle: "paramsTitle",
    i18nThreshold: "thresholdDb",
    i18nMinSilence: "minSilence",
    i18nMinSpeech: "minSpeech",
    i18nPadBefore: "padBefore",
    i18nPadAfter: "padAfter",
    i18nProtectWords: "protectWords",
    i18nTightCut: "tightCut",
    btnAutoThreshold: "btnAutoThreshold",
    btnAnalyze: "btnAnalyze",
    i18nPreviewTitle: "previewTitle",
    waveFit: "waveFit",
    i18nLegKept: "legKept",
    i18nLegCut: "legCut",
    i18nLegSound: "legSound",
    i18nLegSaved: "legSaved",
    i18nLegThreshold: "legThreshold",
    i18nLegOutside: "legOutside",
    i18nFollowPlayback: "followPlayback",
    i18nWaveHelp: "waveHelp",
    i18nListHelp: "listHelp",
    btnApply: "btnApply",
    i18nLogTitle: "logTitle",
    btnCopyLog: "btnCopyLog",
    btnClearLog: "btnClearLog",
    btnUndo: "btnUndo",
    btnKeep: "btnKeep",
  };
  for (const id of Object.keys(map)) {
    const el = $(id);
    if (el) el.textContent = tr(map[id]);
  }
  $("presetName").placeholder = tr("presetPlaceholder");
  if (!currentSeq) $("sequenceLabel").textContent = tr("seqUnread");
  $("waveViewMode").textContent = waveView === "voice" ? tr("viewVoice") : tr("viewDb");
  updatePresetDirtyState();
  setScopeMode(scopeMode);
  renderUndoBar();
  if (currentPlan) renderResult();
}

$("btnRead").addEventListener("click", runAction(handleReadSequence));
$("btnAnalyze").addEventListener("click", runAction(handleAnalyze));
$("btnAutoThreshold").addEventListener("click", runAction(handleAutoThreshold));
$("btnApply").addEventListener("click", runAction(handleApply));
$("btnUndo").addEventListener("click", runAction(handleUndo));
$("btnKeep").addEventListener("click", runAction(handleKeep));
$("btnCopyLog").addEventListener("click", runAction(handleCopyLog));
$("btnClearLog").addEventListener("click", () => {
  logLines = [];
  $("logArea").value = "";
});

$("scopeFull").addEventListener("click", () => setScopeMode("full"));
$("scopeSelection").addEventListener("click", () => setScopeMode("selection"));
$("scopeInOut").addEventListener("click", () => setScopeMode("inout"));

$("presetSelect").addEventListener("change", runSync(selectPreset));
$("btnSavePreset").addEventListener("click", runSync(saveToCurrentPreset));
$("btnResetPreset").addEventListener("click", runSync(() => displayParams(activePreset().params)));
$("btnCreatePreset").addEventListener("click", runSync(createPreset));
$("btnRenamePreset").addEventListener("click", runSync(renamePreset));
$("btnDeletePreset").addEventListener("click", runSync(deletePreset));
for (const k of Object.keys(DEFAULT_PARAMS)) $(k).addEventListener("input", updatePresetDirtyState);

$("panelVersion").textContent = "v" + PANEL_VERSION;

$("uiLang").value = uiLang;
$("uiLang").addEventListener("change", () => {
  uiLang = $("uiLang").value;
  writeStorage("quietcut.uiLang", uiLang);
  applyTranslations();
  checkEngine();
});

$("whisperLang").value = readStorage("quietcut.whisperLang", "auto");
$("whisperLang").addEventListener("change", () => {
  writeStorage("quietcut.whisperLang", $("whisperLang").value);
  if ($("protectWords").checked) scheduleReanalyze();
});

$("showLog").checked = readStorage("quietcut.showLog", false);
setVisible("logCard", $("showLog").checked);
$("showLog").addEventListener("change", () => {
  writeStorage("quietcut.showLog", $("showLog").checked);
  setVisible("logCard", $("showLog").checked);
  if ($("showLog").checked) flushLog();
});

$("liteMode").checked = readStorage("quietcut.liteMode", false);
$("content").classList.toggle("lite", $("liteMode").checked);
$("liteMode").addEventListener("change", () => {
  writeStorage("quietcut.liteMode", $("liteMode").checked);
  $("content").classList.toggle("lite", $("liteMode").checked);
});

$("followPremiere").checked = readStorage("quietcut.followPremiere", true);
$("followPremiere").addEventListener("change", () => {
  writeStorage("quietcut.followPremiere", $("followPremiere").checked);
  if (!$("followPremiere").checked) {
    playheadSec = null;
    drawPlayhead();
  }
});

$("markSequence").checked = readStorage("quietcut.markSequence", false);
$("markSequence").addEventListener("change", () => {
  writeStorage("quietcut.markSequence", $("markSequence").checked);
  scheduleTimelineMarkers();
});

$("btnSettings").addEventListener("click", () => {
  const open = $("settingsCard").classList.contains("hidden");
  setVisible("settingsCard", open);
  $("btnSettings").classList.toggle("active", open);
});

$("protectWords").checked = readStorage("quietcut.protectWords", true);
$("protectWords").addEventListener("change", () => {
  writeStorage("quietcut.protectWords", $("protectWords").checked);
  scheduleReanalyze();
});

$("tightCut").checked = readStorage("quietcut.tightCut", true);
$("tightCut").addEventListener("change", () => {
  writeStorage("quietcut.tightCut", $("tightCut").checked);
  scheduleReanalyze();
});

loadPresets();
renderPresets();
displayParams(activePreset().params);
initWaveformInteractions();
applyTranslations();

function monitorEngine() {
  setTimeout(async () => {
    if (!busy) await checkEngine();
    monitorEngine();
  }, $("engineStatus").className !== "ok" ? 4000 : 30000);
}
checkEngine().then(monitorEngine);
log("QuietCut v" + PANEL_VERSION + " ready.");
