// Διαχείριση Ρυθμίσεων του Siphon Popup (chrome.storage.sync & έλεγχος /api/health)

document.addEventListener("DOMContentLoaded", () => {
  const urlInp = document.getElementById("backend-url");
  const keyInp = document.getElementById("api-key");
  const plInp = document.getElementById("default-playlist");
  const saveBtn = document.getElementById("save-btn");
  const statusBox = document.getElementById("status-box");
  const dashLink = document.getElementById("open-dashboard");

  function showStatus(text, isOk) {
    statusBox.hidden = false;
    statusBox.className = `status-box ${isOk ? "status-ok" : "status-err"}`;
    statusBox.textContent = text;
  }

  chrome.storage.sync.get(
    {
      backendUrl: "http://100.89.209.78:8000",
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
      showStatus("Έλεγχος σύνδεσης με το Siphon...", true);
      chrome.runtime.sendMessage(
        {
          type: "SIPHON_HEALTH",
          settings: { backendUrl, apiKey },
        },
        (res) => {
          if (res && res.ok && res.data) {
            const d = res.data;
            showStatus(
              `Συνδέθηκε! yt-dlp ${d.yt_dlp_version} • Στην ουρά: ${d.pending_jobs} • Review: ${d.needs_review_jobs}`,
              true
            );
          } else {
            showStatus((res && res.error) || "Αποτυχία σύνδεσης με το backend.", false);
          }
        }
      );
    });
  });
});
