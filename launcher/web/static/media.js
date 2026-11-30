"use strict";

const mediaApps = {
  chat: { service: "open-webui", port: 3001, start: "only-chat" },
  images: { service: "comfyui", port: 8190, start: "images-async" },
};
const canEmbedMedia = location.hostname === "launcher.az-ai.localhost";
const pendingMediaActions = new Set();

function mediaUrl(app) {
  const host = canEmbedMedia ? "apps.az-ai.localhost" :
    (location.hostname === "localhost" ? "127.0.0.1" : "localhost");
  return `http://${host}:${app.port}`;
}

function mediaButton(key, action) {
  return el("button", { type: "button", class: `btn${key === "start" ? " primary" : key === "stop" ? " danger" : ""}`, text: t(`media.${key}`),
    "data-media-action": action, onclick: () => {
      if (action !== "images-stop" || window.confirm(t("layout.mediaStopConfirm"))) changeMediaService(action);
    } });
}

async function changeMediaService(action) {
  if (pendingMediaActions.size) return;
  pendingMediaActions.add(action);
  updateMediaStatus();
  try {
    await api("/api/parity/stack", { method: "POST", body: { action } });
  } catch (error) {
    toast(t("actions.failed", { error: error.message }));
  } finally {
    pendingMediaActions.delete(action);
    await refreshStatus();
  }
}

function mediaView(id) {
  const app = mediaApps[id];
  const url = mediaUrl(app);
  const chatControls = id === "chat" ? [
    mediaButton("startComfy", mediaApps.images.start),
    el("a", { class: "btn", id: "image-settings", href: `${url}/admin/settings/images`, target: "_blank",
      rel: "noopener noreferrer", hidden: true, text: t("media.settings") }),
    el("a", { class: "btn", href: "/api/chat/workflow", download: "az-chat-fast.json", text: t("media.workflow") }),
  ] : [];

  return [el("section", { class: "card media-panel", id: "media-panel" },
    el("div", { class: "media-head" },
      el("h2", { text: id === "chat" ? "Open WebUI" : "ComfyUI" }),
      el("a", { class: "btn", id: "media-open", href: url, target: "_blank", rel: "noopener noreferrer",
        hidden: true }, t("layout.openSeparate"), icon("popout"))),
    el("div", { class: "parity-actions" }, mediaButton("start", app.start), ...chatControls),
    el("p", { class: "muted", id: "media-status", role: "status" }),
    el("p", { class: "help", id: "media-guide", hidden: true,
      text: t(id === "chat" ? "media.chatGuide" : "media.imagesGuide") }),
    el("p", { class: "help", id: "media-external-only", hidden: true, text: t("media.externalOnly") }),
    el("div", { id: "media-frame" }),
    id === "images" ? dangerZone(mediaButton("stop", "images-stop")) : null)];
}

function updateMediaStatus() {
  const panel = $("media-panel");
  if (!panel) return;
  const app = mediaApps[state.section];
  const services = state.status?.services || [];
  const service = services.find(({ id }) => id === app.service);
  const comfy = services.find(({ id }) => id === mediaApps.images.service);
  const ready = service?.state === "ready";
  const busy = pendingMediaActions.size > 0;

  const key = busy ? "working" : state.statusError ? "unavailable" :
    !service ? "checking" : ready ? "ready" : service.up ? "waiting" : "offline";
  const status = $("media-status");
  const message = t(`media.${key}`, { service: service?.name || t(`nav.${state.section}`) });
  status.classList.toggle("empty", !ready);
  if (status.textContent !== message) status.textContent = message;

  panel.querySelectorAll("[data-media-action]").forEach((button) => {
    const action = button.dataset.mediaAction;
    button.setAttribute("aria-busy", String(pendingMediaActions.has(action)));
    button.disabled = busy || (action === "images-stop" ? !comfy?.up :
      action === "images-async" ? comfy?.state === "ready" : ready);
  });
  if (state.section === "chat") {
    panel.querySelector('[data-media-action="images-async"]').hidden = !ready || comfy?.state === "ready";
  }
  $("media-open").hidden = !ready;
  $("media-guide").hidden = !ready;
  if ($("image-settings")) $("image-settings").hidden = !ready;

  $("media-external-only").hidden = !ready || canEmbedMedia;
  const frame = $("media-frame");
  if (canEmbedMedia && ready && !frame.firstChild) {
    frame.append(el("iframe", {
      src: mediaUrl(app), title: service.name, referrerpolicy: "no-referrer",
      sandbox: "allow-scripts allow-same-origin allow-forms allow-downloads allow-popups",
    }));
  } else if (service && !ready && frame.firstChild) {
    frame.replaceChildren();
  }
}
