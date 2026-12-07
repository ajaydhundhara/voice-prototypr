import {
  Room,
  RoomEvent,
  Track,
  createLocalAudioTrack,
  type LocalAudioTrack,
} from "livekit-client";
import "./style.css";

const el = <T extends HTMLElement>(id: string) =>
  document.getElementById(id) as T;
const start = el<HTMLButtonElement>("start");
const end = el<HTMLButtonElement>("end");
const mute = el<HTMLButtonElement>("mute");
const access = el<HTMLFormElement>("access-form");
const fakeForm = el<HTMLFormElement>("fake-form");
const audioButton = el<HTMLButtonElement>("enable-audio");
const phoneForm = el<HTMLFormElement>("phone-form");
const phoneButton = el<HTMLButtonElement>("phone-call");
let room: Room | undefined;
let mic: LocalAudioTrack | undefined;
let session:
  | { id: string; mode: string; url?: string; token?: string }
  | undefined;
let lastSequence = 0;
let generation = 0;
let timer: ReturnType<typeof setInterval> | undefined;
let reconnectTimer: ReturnType<typeof setTimeout> | undefined;
let enabled = false;
let ending = false;
let starting = false;
let epoch = 0;
let pending: AbortController | undefined;
let syncBusy = false;
let metrics: Record<string, unknown>[] = [];
let audioElements: HTMLMediaElement[] = [];

// Server event times are converted to this browser's clock using heartbeat round trips;
// the lowest-RTT recent sample bounds the error to about half that RTT.
let clockSamples: { rtt: number; offset: number }[] = [];
function clock() {
  return clockSamples.reduce<{ rtt: number; offset: number } | undefined>(
    (best, sample) => (!best || sample.rtt < best.rtt ? sample : best),
    undefined,
  );
}
function localTime(serverSeconds: number) {
  const best = clock();
  return best ? serverSeconds * 1000 - best.offset : undefined;
}

// Audible activity of the assistant track, measured where the user hears it.
const AUDIBLE_RMS = 0.01;
const SILENCE_HANGOVER_MS = 300;
let audioContext: AudioContext | undefined;
let monitor: ReturnType<typeof setInterval> | undefined;
let audible = false;
let lastAudibleAt = 0;
let lastSilentFrom = 0;
let pendingTurn: { turn: number; endedAt: number } | undefined;
let pendingInterrupt: { turn: number; detectedAt: number } | undefined;

function measured(name: string, value: number, turn: number) {
  diagnostic({
    type: "metric",
    name,
    value: Math.round(value),
    turn,
    clock_uncertainty_ms: Math.round((clock()?.rtt ?? NaN) / 2),
  });
}
function onAudibleStart(at: number) {
  if (pendingTurn && at > pendingTurn.endedAt) {
    measured("audible_response_ms", at - pendingTurn.endedAt, pendingTurn.turn);
    pendingTurn = undefined;
  }
}
function onAudibleStop(lastAudible: number) {
  lastSilentFrom = lastAudible;
  if (pendingInterrupt && lastAudible >= pendingInterrupt.detectedAt) {
    measured(
      "audible_stop_after_interrupt_ms",
      lastAudible - pendingInterrupt.detectedAt,
      pendingInterrupt.turn,
    );
    pendingInterrupt = undefined;
  }
}
function monitorTrack(track: MediaStreamTrack) {
  if (!audioContext) return;
  void audioContext.resume();
  const analyser = audioContext.createAnalyser();
  analyser.fftSize = 512; // ~10 ms windows at 48 kHz
  audioContext
    .createMediaStreamSource(new MediaStream([track]))
    .connect(analyser);
  const samples = new Float32Array(analyser.fftSize);
  clearInterval(monitor);
  monitor = setInterval(() => {
    // Background tabs throttle timers, which would corrupt timing measurements.
    if (document.hidden) return;
    analyser.getFloatTimeDomainData(samples);
    let sum = 0;
    for (const sample of samples) sum += sample * sample;
    const now = Date.now();
    if (Math.sqrt(sum / samples.length) >= AUDIBLE_RMS) {
      lastAudibleAt = now;
      if (!audible) {
        audible = true;
        onAudibleStart(now);
      }
    } else if (audible && now - lastAudibleAt > SILENCE_HANGOVER_MS) {
      audible = false;
      onAudibleStop(lastAudibleAt);
    }
  }, 10);
}

function diagnostic(value: Record<string, unknown>) {
  metrics.push({ observed_at: Date.now(), ...value });
  metrics = metrics.slice(-1000);
  el("diagnostics").textContent = metrics
    .slice(-50)
    .map((v) => JSON.stringify(v))
    .join("\n");
}
function error(message: string) {
  el("error").textContent = message;
}
const messages: Record<string, string> = {
  busy: "Another session is active. End it or wait for it to expire.",
  dependencies_not_ready:
    "A required provider or the worker is unavailable. Check service readiness.",
  invalid_access_code: "That access code was not accepted.",
  authentication_required: "Unlock the demo with your access code.",
  recognition_failed:
    "Speech could not be recognized. Please try a short sentence.",
  response_failed:
    "The reply could not finish. Try again; if speech stays unavailable, restart the worker.",
  speech_unavailable:
    "Speech output is unavailable. Check Qwen and restart the worker.",
  utterance_too_long:
    "Please pause and try a shorter utterance (under 30 seconds).",
  project_unavailable:
    "The project information failed its checks. Ask the operator to fix it, then start again.",
  phone_calls_not_configured:
    "Phone calls are not set up. Add SIP_TRUNK_ID and restart the services.",
  call_not_answered: "The call was not answered, was busy, or was rejected.",
  call_start_failed: "The call could not be started. Try again.",
  access_code_required:
    "Phone calls from a public address need DEMO_ACCESS_CODE to be set. Set it, or open the page on this machine.",
  cleanup_pending:
    "Microphone stopped. Cloud cleanup is pending; capacity stays reserved until cleanup succeeds.",
};
async function api(
  path: string,
  method = "GET",
  body?: unknown,
  signal?: AbortSignal,
) {
  const result = await fetch(path, {
    method,
    credentials: "same-origin",
    signal,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!result.ok) {
    const data = await result.json().catch(() => ({}));
    throw new Error(
      messages[data.detail] || `Request failed (${result.status}).`,
    );
  }
  return result.status === 204 ? undefined : result.json();
}
function receive(event: any) {
  if (
    !session ||
    event.session !== session.id ||
    !Number.isInteger(event.sequence) ||
    event.sequence <= lastSequence ||
    event.generation < generation
  )
    return;
  lastSequence = event.sequence;
  generation = event.generation;
  if (event.type === "turn_started") {
    const endedAt = localTime(event.speech_ended_at);
    pendingTurn =
      endedAt === undefined ? undefined : { turn: event.turn, endedAt };
  } else if (event.type === "interrupted" && event.prior_state === "speaking") {
    const detectedAt = localTime(event.detected_at);
    pendingInterrupt = undefined;
    if (detectedAt !== undefined) {
      if (!audible && lastSilentFrom >= detectedAt)
        // Audio already stopped before this data-channel event arrived.
        measured(
          "audible_stop_after_interrupt_ms",
          lastSilentFrom - detectedAt,
          event.turn,
        );
      else pendingInterrupt = { turn: event.turn, detectedAt };
    }
  }
  if (event.type === "transcript") {
    el("empty").hidden = true;
    const item = document.createElement("li");
    const role = document.createElement("strong");
    role.textContent =
      event.role === "user"
        ? "You"
        : event.complete
          ? "AI · emitted"
          : "AI · incomplete";
    item.append(role, document.createTextNode(String(event.text)));
    el("transcripts").append(item);
    while (el("transcripts").children.length > 24)
      el("transcripts").firstChild?.remove();
  } else if (event.type === "response_state") {
    el("response").textContent = event.state;
  } else if (event.type === "call_ended") {
    // The agent finished its script; let the last words reach the speaker before hanging up.
    el("response").textContent = event.outcome
      ? `call ended: ${event.outcome}`
      : "call ended";
    setTimeout(() => void stop(), 1500);
  } else if (event.type === "action_requested") {
    // Nothing is wired to these yet, so the review log is the only record that one is owed.
    diagnostic({ type: event.type, action: event.action, turn: event.turn });
  } else if (event.type === "listening_state") {
    if (!mic?.isMuted) el("listening").textContent = event.state;
  } else if (event.type === "error") {
    error(
      messages[event.code] ||
        "The voice connection needs attention. End and try again.",
    );
  } else if (event.type === "metric" || event.type === "interrupted") {
    diagnostic({
      type: event.type,
      name: event.name,
      value: event.value,
      reason: event.reason,
      prior_state: event.prior_state,
      generation: event.generation,
      turn: event.turn,
      sequence: event.sequence,
      server_at: event.at,
    });
  }
}
async function sync() {
  if (!session || syncBusy) return;
  syncBusy = true;
  const current = session;
  try {
    const sentAt = Date.now();
    const beat = await api(
      `/voice/sessions/${current.id}/heartbeat`,
      "POST",
      undefined,
      AbortSignal.timeout(4000),
    );
    const receivedAt = Date.now();
    if (typeof beat?.server_time === "number") {
      clockSamples.push({
        rtt: receivedAt - sentAt,
        offset: beat.server_time * 1000 - (sentAt + receivedAt) / 2,
      });
      clockSamples = clockSamples.slice(-15);
    }
    if (current.mode === "fake") {
      const events = await api(
        `/voice/sessions/${current.id}/events?after=${lastSequence}`,
        "GET",
        undefined,
        AbortSignal.timeout(4000),
      );
      if (session === current) events.forEach(receive);
    }
  } catch (err) {
    if (session === current) {
      // A phone call's session disappears when either side hangs up; that is a normal end.
      if (current.mode !== "phone") error((err as Error).message);
      await stop();
    }
  } finally {
    syncBusy = false;
  }
}
async function stop() {
  if (ending) return;
  ending = true;
  ++epoch;
  pending?.abort();
  pending = undefined;
  clearInterval(timer);
  clearTimeout(reconnectTimer);
  timer = reconnectTimer = undefined;
  clearInterval(monitor);
  monitor = undefined;
  void audioContext?.close();
  audioContext = undefined;
  audible = false;
  pendingTurn = pendingInterrupt = undefined;
  clockSamples = [];
  const old = session;
  session = undefined;
  const oldRoom = room;
  room = undefined;
  mic?.stop();
  mic = undefined;
  audioElements.forEach((audio) => {
    audio.pause();
    audio.srcObject = null;
    audio.remove();
  });
  audioElements = [];
  fakeForm.hidden = true;
  audioButton.hidden = true;
  end.disabled = mute.disabled = true;
  el("listening").textContent = "Microphone off";
  el("response").textContent = "Idle";
  el("connection").textContent = "Ended";
  el("transcripts").replaceChildren();
  el("empty").hidden = false;
  await oldRoom?.disconnect(true);
  if (old) {
    try {
      await api(
        `/voice/sessions/${old.id}`,
        "DELETE",
        undefined,
        AbortSignal.timeout(5000),
      );
    } catch (err) {
      error((err as Error).message);
    }
  }
  ending = false;
  start.disabled = phoneButton.disabled = !enabled || starting;
  renderCalls();
}
access.addEventListener("submit", async (event) => {
  event.preventDefault();
  error("");
  try {
    await api("/voice/access", "POST", {
      code: el<HTMLInputElement>("code").value,
    });
    el<HTMLInputElement>("code").value = "";
    access.hidden = true;
    enabled = true;
    start.disabled = phoneButton.disabled = false;
  } catch (err) {
    error((err as Error).message);
  }
});
start.addEventListener("click", async () => {
  if (starting || session) return;
  starting = true;
  start.disabled = phoneButton.disabled = true;
  end.disabled = false;
  renderCalls();
  error("");
  const attempt = ++epoch;
  pending = new AbortController();
  // Created inside the click so the browser allows it to run.
  audioContext = new AudioContext();
  try {
    lastSequence = generation = 0;
    metrics = [];
    if (openAccess) await unlockOpenAccess(pending.signal);
    const created = await api(
      "/voice/sessions",
      "POST",
      { call: callType },
      pending.signal,
    );
    if (attempt !== epoch) return;
    session = created;
    el("connection").textContent =
      created.mode === "fake" ? "Fake adapter session" : "Connecting…";
    if (created.mode === "fake") {
      fakeForm.hidden = false;
      el("listening").textContent = "Text simulation";
    } else {
      const activeRoom = new Room({ adaptiveStream: false, dynacast: false });
      room = activeRoom;
      activeRoom.on(
        RoomEvent.TrackSubscribed,
        (track, _publication, participant) => {
          if (
            participant.identity !== `worker-${created.id}` ||
            track.kind !== Track.Kind.Audio
          )
            return;
          const audio = track.attach();
          audio.autoplay = true;
          document.body.append(audio);
          monitorTrack(track.mediaStreamTrack);
          audioElements.push(audio);
          audio.play().catch(() => {
            audioButton.hidden = false;
          });
        },
      );
      activeRoom.on(
        RoomEvent.DataReceived,
        (data, participant, _kind, topic) => {
          if (
            participant?.identity !== `worker-${created.id}` ||
            topic !== "voice.event"
          )
            return;
          try {
            receive(JSON.parse(new TextDecoder().decode(data)));
          } catch {
            /* reject malformed data */
          }
        },
      );
      activeRoom.on(RoomEvent.AudioPlaybackStatusChanged, () => {
        audioButton.hidden = activeRoom.canPlaybackAudio;
      });
      activeRoom.on(RoomEvent.Reconnecting, () => {
        el("connection").textContent = "Reconnecting…";
        clearTimeout(reconnectTimer);
        reconnectTimer = setTimeout(() => {
          error("Reconnection timed out. Start a new session.");
          void stop();
        }, 15000);
      });
      activeRoom.on(RoomEvent.Reconnected, () => {
        clearTimeout(reconnectTimer);
        el("connection").textContent = "Connected";
      });
      activeRoom.on(RoomEvent.Disconnected, () => {
        if (room === activeRoom) void stop();
      });
      await activeRoom.connect(created.url!, created.token!);
      if (attempt !== epoch) {
        await activeRoom.disconnect(true);
        return;
      }
      const track = await createLocalAudioTrack({
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
      });
      if (attempt !== epoch) {
        track.stop();
        return;
      }
      mic = track;
      diagnostic({
        type: "capture_settings",
        settings: track.mediaStreamTrack.getSettings(),
        supported: navigator.mediaDevices.getSupportedConstraints(),
      });
      await activeRoom.localParticipant.publishTrack(track);
      if (attempt !== epoch) {
        track.stop();
        return;
      }
      await activeRoom.startAudio().catch(() => {
        audioButton.hidden = false;
      });
      mute.disabled = false;
      mute.textContent = "Mute";
      el("connection").textContent = "Connected";
      el("listening").textContent = "Listening";
    }
    timer = setInterval(() => void sync(), 2000);
    await sync();
  } catch (err) {
    const name = (err as Error).name;
    if (name !== "AbortError")
      error(
        name === "NotAllowedError"
          ? "Microphone permission was denied. Allow microphone access in Chrome, then Start again."
          : name === "NotFoundError"
            ? "No microphone is available. Connect a device and try again."
            : (err as Error).message,
      );
    await stop();
  } finally {
    starting = false;
    if (!session && !ending) start.disabled = phoneButton.disabled = !enabled;
  }
});
// The agent rings a phone instead of talking to this browser. The page only shows the call's
// state; the conversation happens on the phone, and End hangs up.
phoneForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (starting || session) return;
  const digits = el<HTMLInputElement>("phone")
    .value.replace(/[\s-]/g, "")
    .replace(/^(\+?91|0)(?=\d{10}$)/, "");
  if (!/^\d{10}$/.test(digits)) {
    error("Enter a 10-digit Indian phone number.");
    return;
  }
  starting = true;
  start.disabled = phoneButton.disabled = true;
  renderCalls();
  error("");
  // No cancel while it rings: the server keeps dialling, so End is offered once answered.
  el("connection").textContent = `Ringing +91 ${digits}…`;
  try {
    if (openAccess) await unlockOpenAccess();
    const created = await api("/voice/phone-calls", "POST", {
      to: `+91${digits}`,
      call: callType,
    });
    session = created;
    end.disabled = false;
    el("connection").textContent = "On the phone call";
    el("listening").textContent = "Phone";
    el("response").textContent = "In conversation";
    timer = setInterval(() => void sync(), 2000);
  } catch (err) {
    if ((err as Error).name !== "AbortError") error((err as Error).message);
    await stop();
  } finally {
    starting = false;
    if (!session && !ending) start.disabled = phoneButton.disabled = !enabled;
  }
});
end.addEventListener("click", () => void stop());
mute.addEventListener("click", async () => {
  if (!mic) return;
  try {
    if (mic.isMuted) await mic.unmute();
    else await mic.mute();
    mute.textContent = mic.isMuted ? "Unmute" : "Mute";
    el("listening").textContent = mic.isMuted ? "Muted" : "Listening";
  } catch {
    error("Microphone could not be changed. End and try again.");
  }
});
audioButton.addEventListener("click", () => {
  void audioContext?.resume();
  void room
    ?.startAudio()
    .catch(() => error("Audio playback is blocked by the browser."));
});
fakeForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!session) return;
  try {
    await api(`/voice/sessions/${session.id}/turn`, "POST", {
      text: el<HTMLInputElement>("text").value,
    });
    el<HTMLInputElement>("text").value = "";
    await sync();
  } catch (err) {
    error((err as Error).message);
  }
});
el("export").addEventListener("click", () => {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(metrics, null, 2)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "voice-timings.json";
  link.click();
  URL.revokeObjectURL(url);
});
window.addEventListener("pagehide", () => {
  mic?.stop();
  if (session)
    void fetch(`/voice/sessions/${session.id}`, {
      method: "DELETE",
      credentials: "same-origin",
      keepalive: true,
    });
  void room?.disconnect(true);
});
// The operator picks which call the agent runs; the id goes to the API, which passes it to
// the worker. An empty id means the project's default call.
let callType = "";
let callChoices: { id: string; label: string }[] = [];
function renderCalls() {
  const holder = el("calls");
  holder.hidden = callChoices.length < 2;
  for (const button of Array.from(
    holder.querySelectorAll<HTMLButtonElement>("button"),
  )) {
    const chosen = button.dataset.call === callType;
    button.setAttribute("aria-pressed", chosen ? "true" : "false");
    button.disabled = starting || !!session;
  }
}
async function loadCalls() {
  const { calls } = await api("/voice/calls");
  callChoices = calls ?? [];
  callType = callChoices[0]?.id ?? "";
  const holder = el("calls");
  holder.textContent = "";
  for (const choice of callChoices) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = choice.label;
    button.dataset.call = choice.id;
    button.addEventListener("click", () => {
      if (starting || session) return;
      callType = choice.id;
      renderCalls();
    });
    holder.append(button);
  }
  renderCalls();
}

// Without a configured access code, the page unlocks itself; the cookie it receives still
// identifies the session owner, and is refreshed before each start because it expires.
let openAccess = false;
async function unlockOpenAccess(signal?: AbortSignal) {
  await api("/voice/access", "POST", { code: "" }, signal);
  openAccess = enabled = true;
  start.disabled = phoneButton.disabled = starting || !!session;
}
api("/health")
  .then(async (health) => {
    if (health.access === "open") await unlockOpenAccess();
    else access.hidden = false;
    el("connection").textContent =
      health.status === "ready" ? "Ready when you are" : "Setup required";
    diagnostic(health);
    phoneForm.hidden = !health.phone;
    await loadCalls().catch(() => {});
    if (health.status !== "ready")
      error(
        "Open Diagnostics for missing configuration or unavailable dependencies.",
      );
  })
  .catch(() => error("The session API is unavailable."));
