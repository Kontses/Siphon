// Διαχείριση Ρυθμίσεων του Siphon Popover (chrome.storage.sync & έλεγχος /api/health)

document.addEventListener("DOMContentLoaded", () => {
  const urlInp = document.getElementById("backend-url");
  const keyInp = document.getElementById("api-key");
  const plInp = document.getElementById("default-playlist");
  const saveBtn = document.getElementById("save-btn");
  const statusRow = document.getElementById("status-row");
  const statusDot = document.getElementById("status-dot");
  const statusText = document.getElementById("status-text");
  const dashLink = document.getElementById("open-dashboard");

  function showStatus(text, isOk) {
    statusRow.hidden = false;
    statusDot.classList.toggle("err", !isOk);
    statusText.textContent = text;
  }

  chrome.storage.sync.get(
    {
      backendUrl: "http://100.89.209.78:27453",
      apiKey: "",
      defaultPlaylist: "",
    },
    (items) => {
      urlInp.value = items.backendUrl;
      keyInp.value = items.apiKey;
      plInp.value = items.defaultPlaylist;
    }
  );

  dashLink.addEventListener("click", (e) => {
    e.preventDefault();
    const base = urlInp.value.trim().replace(/\/+$/, "");
    if (base) {
      chrome.tabs.create({ url: `${base}/` });
    }
  });

  saveBtn.addEventListener("click", () => {
    const backendUrl = urlInp.value.trim().replace(/\/+$/, "");
    const apiKey = keyInp.value.trim();
    const defaultPlaylist = plInp.value.trim();

    chrome.storage.sync.set({ backendUrl, apiKey, defaultPlaylist }, () => {
      showStatus("Έλεγχος σύνδεσης...", true);
      chrome.runtime.sendMessage(
        {
          type: "SIPHON_HEALTH",
          settings: { backendUrl, apiKey },
        },
        (res) => {
          if (res && res.ok && res.data) {
            const d = res.data;
            showStatus(
              `Συνδεδεμένο · yt-dlp ${d.yt_dlp_version} · Ουρά: ${d.pending_jobs}`,
              true
            );
          } else {
            showStatus((res && res.error) || "Αδυναμία σύνδεσης με τον server.", false);
          }
        }
      );
    });
  });
});
