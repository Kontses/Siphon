// Background Service Worker του Siphon (Manifest V3)
// Εκτελεί όλα τα HTTP requests προς το backend (localhost ή Tailscale IP)
// αποφεύγοντας μπλοκαρίσματα Mixed Content (HTTPS -> HTTP), PNA και CORS.

async function getSettings() {
  return new Promise((resolve) => {
    chrome.storage.sync.get(
      {
        backendUrl: "http://100.89.209.78:27453",
        apiKey: "",
        defaultPlaylist: "",
        lastPlaylist: "",
      },
      (items) => resolve(items)
    );
  });
}

async function apiRequest(path, options = {}, overrideSettings = null) {
  const cfg = overrideSettings || (await getSettings());
  const baseUrl = (cfg.backendUrl || "").trim().replace(/\/+$/, "");
  const apiKey = (cfg.apiKey || "").trim();

  if (!baseUrl) {
    return { ok: false, error: "Δεν έχει οριστεί Backend URL στις ρυθμίσεις του Siphon." };
  }
  if (!apiKey) {
    return { ok: false, error: "Δεν έχει οριστεί API Key στις ρυθμίσεις του Siphon." };
  }

  const headers = {
    "X-API-Key": apiKey,
    ...(options.body ? { "Content-Type": "application/json" } : {}),
  };

  try {
    const response = await fetch(`${baseUrl}${path}`, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });

    if (response.status === 204) {
      return { ok: true, status: 204, data: null };
    }

    let payload = null;
    try {
      payload = await response.json();
    } catch (_) {
      payload = null;
    }

    if (!response.ok) {
      const detail = (payload && payload.detail) || `HTTP ${response.status}`;
      return { ok: false, status: response.status, error: detail };
    }

    return { ok: true, status: response.status, data: payload };
  } catch (err) {
    return {
      ok: false,
      error: `Αδυναμία σύνδεσης με το Siphon (${baseUrl}): ${err.message || err}`,
    };
  }
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  (async () => {
    switch (message.type) {
      case "SIPHON_HEALTH": {
        const res = await apiRequest("/api/health", {}, message.settings || null);
        sendResponse(res);
        break;
      }
      case "SIPHON_INGEST": {
        const cfg = await getSettings();
        const playlistName =
          message.payload.playlist_name !== undefined
            ? message.payload.playlist_name
            : cfg.defaultPlaylist || "";
        const body = {
          ...message.payload,
          playlist_name: playlistName || null,
        };
        const res = await apiRequest("/api/ingest", { method: "POST", body });
        sendResponse(res);
        break;
      }
      case "SIPHON_PATCH_JOB": {
        const res = await apiRequest(`/api/jobs/${message.jobId}`, {
          method: "PATCH",
          body: message.payload,
        });
        sendResponse(res);
        break;
      }
      case "SIPHON_DELETE_JOB": {
        const res = await apiRequest(`/api/jobs/${message.jobId}`, {
          method: "DELETE",
        });
        sendResponse(res);
        break;
      }
      case "SIPHON_GET_PLAYLISTS": {
        const cfg = await getSettings();
        const res = await apiRequest("/api/playlists");
        sendResponse({
          ...res,
          lastPlaylist: cfg.lastPlaylist || cfg.defaultPlaylist || "",
        });
        break;
      }
      case "SIPHON_SAVE_LAST_PLAYLIST": {
        chrome.storage.sync.set({ lastPlaylist: message.playlistName || "" }, () => {
          sendResponse({ ok: true });
        });
        break;
      }
      default:
        sendResponse({ ok: false, error: "Άγνωστος τύπος μηνύματος." });
    }
  })();

  // Επιστρέφουμε true για ασύγχρονη κλήση του sendResponse
  return true;
});
