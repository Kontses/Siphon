// Content Script του Siphon για YouTube (watch & playlist) και YouTube Music
// Σχεδίαση Apple HIG με εικονίδιο σιφονιού, γρήγορο preview και Optimistic 1-Click + Frosted Sheet.

(() => {
  const BTN_ID = "siphon-save-button";
  const TOAST_ROOT_ID = "siphon-toast-root";

  // Μινιμαλιστικό διάνυσμα σιφονιού με σταγόνα εκροής σε Apple Music Crimson (#FA233B)
  const SIPHON_BTN_SVG = `
    <svg viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg">
      <path d="M7.5 13.8V8.8a4.5 4.5 0 0 1 9 0v7.2" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"/>
      <path d="M16.5 18.4c-.9 1.2-1.3 1.8-1.3 2.4a1.3 1.3 0 0 0 2.6 0c0-.6-.4-1.2-1.3-2.4z" fill="#FA233B"/>
    </svg>
  `;

  const SIPHON_BADGE_SVG = `
    <svg class="siphon-toast-icon" viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="siphonToastGrad" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0.45" stop-color="#F5F5F7"/>
          <stop offset="1" stop-color="#FA233B"/>
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="14" fill="#252529" stroke="rgba(255,255,255,0.14)" stroke-width="1.5"/>
      <path d="M22 36V24a10 10 0 0 1 20 0v19" fill="none" stroke="url(#siphonToastGrad)" stroke-width="5.8" stroke-linecap="round"/>
      <path d="M42 48.5c-2.2 3-3 4.3-3 5.7a3 3 0 0 0 6 0c0-1.4-.8-2.7-3-5.7z" fill="#FA233B"/>
    </svg>
  `;

  function sendBgMessage(msg) {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage(msg, (response) => {
        if (chrome.runtime.lastError) {
          resolve({ ok: false, error: chrome.runtime.lastError.message });
        } else {
          resolve(response || { ok: false, error: "Χωρίς απάντηση από το background worker." });
        }
      });
    });
  }

  function cleanPreviewMetadata() {
    const isYtMusic = location.hostname === "music.youtube.com";

    if (isYtMusic) {
      const titleEl = document.querySelector("ytmusic-player-bar yt-formatted-string.title");
      const bylineEl = document.querySelector("ytmusic-player-bar .byline");
      const title = (titleEl ? titleEl.textContent : "").trim();
      const artist = (bylineEl ? bylineEl.textContent.split("•")[0] : "").trim();
      if (title) {
        return { artist: artist || "Unknown Artist", title };
      }
    }

    const rawTitleEl =
      document.querySelector("ytd-watch-metadata h1 yt-formatted-string") ||
      document.querySelector("h1.title yt-formatted-string");
    const channelEl =
      document.querySelector("ytd-watch-metadata ytd-channel-name a") ||
      document.querySelector("#owner #channel-name a");

    let rawTitle = (rawTitleEl ? rawTitleEl.textContent : document.title.replace(/ - YouTube$/, "")).trim();
    let rawChannel = (channelEl ? channelEl.textContent : "")
      .trim()
      .replace(/\s*-\s*Topic$/i, "")
      .replace(/VEVO$/i, "")
      .trim();

    rawTitle = rawTitle
      .replace(/[\(\[]\s*(?:official\s*)?(?:music\s*)?(?:hd\s*|4k\s*)?(?:video|audio|lyrics?|lyric\s*video|visualizer|mv)\s*[\)\]]/gi, "")
      .replace(/[\(\[]\s*(?:επίσημο\s*)?(?:βίντεο\s*κλιπ|στίχοι)\s*[\)\]]/gi, "")
      .replace(/[\(\[]\s*(?:hd|hq|4k|1080p)\s*[\)\]]/gi, "")
      .replace(/\s{2,}/g, " ")
      .trim();

    const quotedMatch = rawTitle.match(/^([^"«“\-–—|]+?)\s+["«“]([^"»”]+)["»”]/);
    if (quotedMatch) {
      return { artist: quotedMatch[1].trim(), title: quotedMatch[2].trim() };
    }

    const separators = [" - ", " – ", " — ", " | ", ": "];
    for (const sep of separators) {
      let depth = 0;
      for (let i = 0; i < rawTitle.length; i++) {
        const ch = rawTitle[i];
        if (ch === "(" || ch === "[") depth++;
        else if ((ch === ")" || ch === "]") && depth > 0) depth--;
        else if (depth === 0 && rawTitle.startsWith(sep, i)) {
          const artist = rawTitle.slice(0, i).trim();
          const title = rawTitle.slice(i + sep.length).trim().replace(/^["«“]|["»”]$/g, "");
          if (artist && title) {
            return { artist, title };
          }
        }
      }
    }

    return {
      artist: rawChannel || "Unknown Artist",
      title: rawTitle || "Unknown Title",
    };
  }

  function getCurrentTargetUrl() {
    if (
      location.hostname === "music.youtube.com" &&
      !location.search.includes("v=") &&
      !location.pathname.startsWith("/playlist") &&
      !location.pathname.startsWith("/browse/MPRE") &&
      !location.pathname.startsWith("/browse/VL")
    ) {
      const titleLink = document.querySelector("ytmusic-player-bar a.yt-simple-endpoint[href*='watch?v=']");
      if (titleLink && titleLink.href) {
        return titleLink.href;
      }
    }
    return location.href;
  }

  function ensureToastRoot() {
    let root = document.getElementById(TOAST_ROOT_ID);
    if (!root) {
      root = document.createElement("div");
      root.id = TOAST_ROOT_ID;
      document.body.appendChild(root);
    }
    return root;
  }

  function showToast({ header, message, isError = false, job = null }) {
    const root = ensureToastRoot();
    const toast = document.createElement("div");
    toast.className = `siphon-toast${isError ? " siphon-toast-error" : ""}`;

    const top = document.createElement("div");
    top.className = "siphon-toast-top";
    top.innerHTML = SIPHON_BADGE_SVG;

    const body = document.createElement("div");
    body.className = "siphon-toast-body";

    const headerEl = document.createElement("div");
    headerEl.className = "siphon-toast-header";
    headerEl.textContent = header;
    body.appendChild(headerEl);

    const msgEl = document.createElement("div");
    msgEl.className = "siphon-toast-track";
    msgEl.textContent = message;
    body.appendChild(msgEl);

    top.appendChild(body);
    toast.appendChild(top);

    let timerId = null;
    const dismiss = () => {
      if (timerId) clearTimeout(timerId);
      toast.remove();
    };

    if (job && job.id) {
      const actions = document.createElement("div");
      actions.className = "siphon-toast-actions";

      const undoBtn = document.createElement("button");
      undoBtn.className = "siphon-mini-btn";
      undoBtn.textContent = "Αναίρεση";
      undoBtn.addEventListener("click", async () => {
        dismiss();
        const res = await sendBgMessage({ type: "SIPHON_DELETE_JOB", jobId: job.id });
        if (res.ok) {
          showToast({ header: "Siphon", message: "Η προσθήκη ακυρώθηκε." });
        }
      });

      const editBtn = document.createElement("button");
      editBtn.className = "siphon-mini-btn siphon-mini-btn-primary";
      editBtn.textContent = "Επεξεργασία";
      editBtn.addEventListener("click", async () => {
        dismiss();
        await openEditModal(job);
      });

      actions.appendChild(undoBtn);
      actions.appendChild(editBtn);
      toast.appendChild(actions);

      const bar = document.createElement("div");
      bar.className = "siphon-progress-bar";
      toast.appendChild(bar);
    }

    root.appendChild(toast);
    timerId = setTimeout(dismiss, 5000);
  }

  async function openEditModal(job) {
    await sendBgMessage({
      type: "SIPHON_PATCH_JOB",
      jobId: job.id,
      payload: { hold: true },
    });

    const plResp = await sendBgMessage({ type: "SIPHON_GET_PLAYLISTS" });
    const playlists = (plResp.ok && plResp.data && plResp.data.playlists) || [];
    const initialPlaylist = job.playlist_name || plResp.lastPlaylist || "";

    const preview = cleanPreviewMetadata();
    const initArtist = job.override_artist || job.detected_artist || preview.artist;
    const initTitle = job.override_title || job.detected_title || preview.title;
    const initAlbum = job.override_album || job.detected_album || "";

    const backdrop = document.createElement("div");
    backdrop.className = "siphon-modal-backdrop";

    const modal = document.createElement("div");
    modal.className = "siphon-modal";
    modal.innerHTML = `
      <h3>Επεξεργασία Κομματιού</h3>
      <div class="siphon-field">
        <label>Καλλιτέχνης</label>
        <input type="text" id="siphon-inp-artist" />
      </div>
      <div class="siphon-field">
        <label>Τίτλος</label>
        <input type="text" id="siphon-inp-title" />
      </div>
      <div class="siphon-field">
        <label>Άλμπουμ</label>
        <input type="text" id="siphon-inp-album" placeholder="Αυτόματο / Singles" />
      </div>
      <div class="siphon-field">
        <label>Λίστα (.m3u)</label>
        <select id="siphon-sel-playlist">
          <option value="">Χωρίς λίστα</option>
          <option value="__NEW__">+ Νέα λίστα...</option>
        </select>
      </div>
      <div class="siphon-field" id="siphon-new-pl-wrap" style="display:none;">
        <label>Όνομα Νέας Λίστας</label>
        <input type="text" id="siphon-inp-new-pl" placeholder="π.χ. Chill, Gym" />
      </div>
      <div class="siphon-modal-footer">
        <button type="button" class="siphon-mini-btn" id="siphon-modal-cancel">Ακύρωση</button>
        <button type="button" class="siphon-mini-btn siphon-mini-btn-primary" id="siphon-modal-save">Αποθήκευση</button>
      </div>
    `;

    backdrop.appendChild(modal);
    document.body.appendChild(backdrop);

    const artistInp = modal.querySelector("#siphon-inp-artist");
    const titleInp = modal.querySelector("#siphon-inp-title");
    const albumInp = modal.querySelector("#siphon-inp-album");
    const plSelect = modal.querySelector("#siphon-sel-playlist");
    const newPlWrap = modal.querySelector("#siphon-new-pl-wrap");
    const newPlInp = modal.querySelector("#siphon-inp-new-pl");

    artistInp.value = initArtist;
    titleInp.value = initTitle;
    albumInp.value = initAlbum;

    const allNames = new Set(playlists);
    if (initialPlaylist) allNames.add(initialPlaylist);
    for (const name of allNames) {
      const opt = document.createElement("option");
      opt.value = name;
      opt.textContent = name;
      plSelect.insertBefore(opt, plSelect.lastElementChild);
    }
    plSelect.value = initialPlaylist || "";

    plSelect.addEventListener("change", () => {
      newPlWrap.style.display = plSelect.value === "__NEW__" ? "block" : "none";
      if (plSelect.value === "__NEW__") newPlInp.focus();
    });

    modal.addEventListener("keydown", (e) => e.stopPropagation());

    modal.querySelector("#siphon-modal-cancel").addEventListener("click", async () => {
      backdrop.remove();
      await sendBgMessage({ type: "SIPHON_DELETE_JOB", jobId: job.id });
      showToast({ header: "Siphon", message: "Η λήψη ακυρώθηκε." });
    });

    modal.querySelector("#siphon-modal-save").addEventListener("click", async () => {
      const chosenPlaylist =
        plSelect.value === "__NEW__" ? newPlInp.value.trim() : plSelect.value.trim();

      const res = await sendBgMessage({
        type: "SIPHON_PATCH_JOB",
        jobId: job.id,
        payload: {
          artist: artistInp.value.trim(),
          title: titleInp.value.trim(),
          album: albumInp.value.trim(),
          playlist_name: chosenPlaylist,
          requeue: true,
        },
      });

      await sendBgMessage({
        type: "SIPHON_SAVE_LAST_PLAYLIST",
        playlistName: chosenPlaylist,
      });

      backdrop.remove();
      if (res.ok) {
        showToast({
          header: "Προστέθηκε στη Βιβλιοθήκη",
          message: `${artistInp.value.trim()} — ${titleInp.value.trim()}`,
        });
      } else {
        showToast({
          header: "Σφάλμα",
          message: res.error || "Αποτυχία ενημέρωσης metadata.",
          isError: true,
        });
      }
    });

    artistInp.focus();
  }

  async function handleSiphonClick(btn, isPlaylistPage) {
    const targetUrl = getCurrentTargetUrl();
    const preview = cleanPreviewMetadata();

    btn.classList.add("siphon-loading");
    const labelSpan = btn.querySelector(".siphon-btn-label");
    const originalText = labelSpan.textContent;
    labelSpan.textContent = "Προσθήκη...";

    const res = await sendBgMessage({
      type: "SIPHON_INGEST",
      payload: { url: targetUrl },
    });

    btn.classList.remove("siphon-loading");

    if (!res.ok) {
      labelSpan.textContent = originalText;
      showToast({
        header: "Σφάλμα Siphon",
        message: res.error || "Αδυναμία σύνδεσης με τον server.",
        isError: true,
      });
      return;
    }

    const { queued_count, skipped_duplicates, jobs } = res.data;
    labelSpan.textContent = "Στη Βιβλιοθήκη ✓";
    setTimeout(() => {
      labelSpan.textContent = originalText;
    }, 3000);

    if (queued_count === 0 && skipped_duplicates > 0) {
      showToast({
        header: "Ήδη στη Βιβλιοθήκη",
        message: isPlaylistPage
          ? `Όλα τα κομμάτια (${skipped_duplicates}) υπάρχουν ήδη.`
          : `${preview.artist} — ${preview.title}`,
      });
      return;
    }

    if (isPlaylistPage || queued_count > 1) {
      const dupNote = skipped_duplicates > 0 ? ` (${skipped_duplicates} υπάρχουν ήδη)` : "";
      showToast({
        header: "Λίστα στην Ουρά",
        message: `${queued_count} κομμάτια προστέθηκαν${dupNote}.`,
      });
      return;
    }

    const createdJob = jobs && jobs[0];
    const shownArtist = (createdJob && createdJob.detected_artist) || preview.artist;
    const shownTitle = (createdJob && createdJob.detected_title) || preview.title;

    showToast({
      header: "Προστέθηκε στη Βιβλιοθήκη",
      message: `${shownArtist} — ${shownTitle}`,
      job: createdJob,
    });
  }

  function findMountTarget() {
    const host = location.hostname;
    const path = location.pathname;

    if (host === "music.youtube.com") {
      if (
        path.startsWith("/playlist") ||
        path.startsWith("/browse/MPRE") ||
        path.startsWith("/browse/VL")
      ) {
        const plActions =
          document.querySelector("ytmusic-responsive-header-renderer #buttons") ||
          document.querySelector("ytmusic-detail-header-renderer #buttons");
        if (plActions) return { container: plActions, isPlaylist: true };
      }
      const playerRight = document.querySelector("ytmusic-player-bar .right-controls-buttons");
      if (playerRight) return { container: playerRight, isPlaylist: false };
      return null;
    }

    if (path === "/playlist") {
      const plContainer =
        document.querySelector("yt-page-header-view-model yt-flexible-actions-view-model") ||
        document.querySelector("ytd-playlist-header-renderer .immersive-header-content .metadata-action-bar") ||
        document.querySelector("ytd-playlist-header-renderer #top-level-buttons-computed");
      if (plContainer) return { container: plContainer, isPlaylist: true };
      return null;
    }

    if (path === "/watch") {
      const watchActions =
        document.querySelector("ytd-watch-metadata #actions #top-level-buttons-computed") ||
        document.querySelector("ytd-watch-metadata #owner") ||
        document.querySelector("#above-the-fold #top-level-buttons-computed");
      if (watchActions) return { container: watchActions, isPlaylist: false };
    }

    return null;
  }

  function injectButtonIfNeeded() {
    const target = findMountTarget();
    const existing = document.getElementById(BTN_ID);

    if (!target) {
      if (existing) existing.remove();
      return;
    }

    const desiredLabel = target.isPlaylist ? "Siphon Playlist" : "Siphon";

    if (existing) {
      if (existing.parentElement !== target.container) {
        target.container.appendChild(existing);
      }
      const lbl = existing.querySelector(".siphon-btn-label");
      if (lbl && !existing.classList.contains("siphon-loading") && !lbl.textContent.includes("✓")) {
        lbl.textContent = desiredLabel;
      }
      existing.dataset.isPlaylist = target.isPlaylist ? "1" : "0";
      return;
    }

    const btn = document.createElement("button");
    btn.id = BTN_ID;
    btn.type = "button";
    btn.className = "siphon-btn";
    btn.title = "Προσθήκη στη Βιβλιοθήκη μέσω Siphon";
    btn.dataset.isPlaylist = target.isPlaylist ? "1" : "0";
    btn.innerHTML = `${SIPHON_BTN_SVG}<span class="siphon-btn-label">${desiredLabel}</span>`;

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      handleSiphonClick(btn, btn.dataset.isPlaylist === "1");
    });

    target.container.appendChild(btn);
  }

  let debounceTimer = null;
  const scheduleInject = () => {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(injectButtonIfNeeded, 250);
  };

  window.addEventListener("yt-navigate-finish", scheduleInject);
  window.addEventListener("yt-page-data-updated", scheduleInject);
  window.addEventListener("popstate", scheduleInject);

  const observer = new MutationObserver(scheduleInject);
  observer.observe(document.documentElement, { childList: true, subtree: true });

  injectButtonIfNeeded();
})();
