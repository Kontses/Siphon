// Content Script του Siphon για YouTube (watch & playlist) και YouTube Music
// Υλοποιεί έγχυση κουμπιού, γρήγορο client-side regex preview και Optimistic 1-Click + Edit Toast.

(() => {
  const BTN_ID = "siphon-save-button";
  const TOAST_ROOT_ID = "siphon-toast-root";

  const SIPHON_ICON_SVG = `
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
      <path d="M12 3v12"></path>
      <path d="m7 10 5 5 5-5"></path>
      <path d="M5 20h14"></path>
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

  // Γρήγορος client-side καθαρισμός τίτλου για άμεση προεπισκόπηση στο Toast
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

    // Αφαίρεση θορύβου τύπου (Official Video), [Lyrics], [4K] κ.λπ.
    rawTitle = rawTitle
      .replace(/[\(\[]\s*(?:official\s*)?(?:music\s*)?(?:hd\s*|4k\s*)?(?:video|audio|lyrics?|lyric\s*video|visualizer|mv)\s*[\)\]]/gi, "")
      .replace(/[\(\[]\s*(?:επίσημο\s*)?(?:βίντεο\s*κλιπ|στίχοι)\s*[\)\]]/gi, "")
      .replace(/[\(\[]\s*(?:hd|hq|4k|1080p)\s*[\)\]]/gi, "")
      .replace(/\s{2,}/g, " ")
      .trim();

    const separators = [" - ", " – ", " — ", " | ", ": "];
    for (const sep of separators) {
      const idx = rawTitle.indexOf(sep);
      if (idx > 0) {
        const artist = rawTitle.slice(0, idx).trim();
        const title = rawTitle.slice(idx + sep.length).trim().replace(/^["«“]|["»”]$/g, "");
        if (artist && title) {
          return { artist, title };
        }
      }
    }

    return {
      artist: rawChannel || "Unknown Artist",
      title: rawTitle || "Unknown Title",
    };
  }

  function getCurrentTargetUrl() {
    // Σε YouTube Music αν είμαστε σε αναπαραγωγή χωρίς ?v= στο URL, διαβάζουμε το ενεργό video link από το player bar
    if (location.hostname === "music.youtube.com" && !location.search.includes("v=") && !location.pathname.startsWith("/playlist")) {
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

    const headerEl = document.createElement("div");
    headerEl.className = "siphon-toast-header";
    headerEl.textContent = header;
    toast.appendChild(headerEl);

    const msgEl = document.createElement("div");
    msgEl.className = "siphon-toast-track";
    msgEl.textContent = message;
    toast.appendChild(msgEl);

    let timerId = null;
    const dismiss = () => {
      if (timerId) clearTimeout(timerId);
      toast.remove();
    };

    if (job && job.id) {
      const actions = document.createElement("div");
      actions.className = "siphon-toast-actions";

      const editBtn = document.createElement("button");
      editBtn.className = "siphon-mini-btn siphon-mini-btn-primary";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", async () => {
        dismiss();
        await openEditModal(job);
      });

      const undoBtn = document.createElement("button");
      undoBtn.className = "siphon-mini-btn";
      undoBtn.textContent = "Undo";
      undoBtn.addEventListener("click", async () => {
        dismiss();
        const res = await sendBgMessage({ type: "SIPHON_DELETE_JOB", jobId: job.id });
        if (res.ok) {
          showToast({ header: "Siphon", message: "Η προσθήκη ακυρώθηκε." });
        }
      });

      actions.appendChild(editBtn);
      actions.appendChild(undoBtn);
      toast.appendChild(actions);

      const bar = document.createElement("div");
      bar.className = "siphon-progress-bar";
      toast.appendChild(bar);
    }

    root.appendChild(toast);
    timerId = setTimeout(dismiss, 5000);
  }

  async function openEditModal(job) {
    // 1. Παγώνουμε αμέσως το job στον worker (status = editing) ώστε να μη ξεκινήσει η λήψη όσο γράφει ο χρήστης
    await sendBgMessage({
      type: "SIPHON_PATCH_JOB",
      jobId: job.id,
      payload: { hold: true },
    });

    // 2. Φέρνουμε τις υπάρχουσες .m3u λίστες για το dropdown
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
      <h3>Επεξεργασία Metadata — Siphon</h3>
      <div class="siphon-field">
        <label>Καλλιτέχνης (Artist)</label>
        <input type="text" id="siphon-inp-artist" />
      </div>
      <div class="siphon-field">
        <label>Τίτλος Κομματιού (Title)</label>
        <input type="text" id="siphon-inp-title" />
      </div>
      <div class="siphon-field">
        <label>Άλμπουμ (προαιρετικό — κενό για αυτόματο / Singles)</label>
        <input type="text" id="siphon-inp-album" placeholder="Singles ή αυτόματο από MusicBrainz" />
      </div>
      <div class="siphon-field">
        <label>Προσθήκη σε Λίστα (.m3u)</label>
        <select id="siphon-sel-playlist">
          <option value="">— Χωρίς λίστα —</option>
          <option value="__NEW__">+ Δημιουργία νέας λίστας...</option>
        </select>
      </div>
      <div class="siphon-field" id="siphon-new-pl-wrap" style="display:none;">
        <label>Όνομα Νέας Λίστας</label>
        <input type="text" id="siphon-inp-new-pl" placeholder="π.χ. Gym, Chill, Greek Rock" />
      </div>
      <div class="siphon-modal-footer">
        <button type="button" class="siphon-mini-btn" id="siphon-modal-cancel">Ακύρωση Λήψης</button>
        <button type="button" class="siphon-mini-btn siphon-mini-btn-primary" id="siphon-modal-save">Αποθήκευση & Λήψη</button>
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

    // Γέμισμα dropdown υπαρχουσών λιστών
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

    // Αποτροπή ενεργοποίησης συντομεύσεων του YouTube (π.χ. space/k/m) όσο πληκτρολογούμε στο modal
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
          header: "Siphon • Στην ουρά",
          message: `${artistInp.value.trim()} — ${titleInp.value.trim()}`,
        });
      } else {
        showToast({
          header: "Σφάλμα Siphon",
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
    labelSpan.textContent = "Αποστολή...";

    const res = await sendBgMessage({
      type: "SIPHON_INGEST",
      payload: {
        url: targetUrl,
      },
    });

    btn.classList.remove("siphon-loading");

    if (!res.ok) {
      labelSpan.textContent = originalText;
      showToast({
        header: "Σφάλμα Siphon",
        message: res.error || "Αποτυχία αποστολής στο backend.",
        isError: true,
      });
      return;
    }

    const { queued_count, skipped_duplicates, jobs } = res.data;
    btn.classList.add("siphon-saved");
    labelSpan.textContent = "Αποθηκεύτηκε ✓";
    setTimeout(() => {
      btn.classList.remove("siphon-saved");
      labelSpan.textContent = originalText;
    }, 3200);

    if (queued_count === 0 && skipped_duplicates > 0) {
      showToast({
        header: "Siphon • Ήδη στη βιβλιοθήκη",
        message: isPlaylistPage
          ? `Όλα τα κομμάτια (${skipped_duplicates}) υπάρχουν ήδη!`
          : `${preview.artist} — ${preview.title}`,
      });
      return;
    }

    if (isPlaylistPage || queued_count > 1) {
      const dupNote = skipped_duplicates > 0 ? ` (${skipped_duplicates} διπλότυπα παραλείφθηκαν)` : "";
      showToast({
        header: "Siphon • Λίστα στην ουρά",
        message: `Προστέθηκαν ${queued_count} κομμάτια για λήψη${dupNote}.`,
      });
      return;
    }

    const createdJob = jobs && jobs[0];
    const shownArtist = (createdJob && createdJob.detected_artist) || preview.artist;
    const shownTitle = (createdJob && createdJob.detected_title) || preview.title;

    showToast({
      header: "Siphon • Αυτόματη Λήψη σε 5s",
      message: `${shownArtist} — ${shownTitle}`,
      job: createdJob,
    });
  }

  function findMountTarget() {
    const host = location.hostname;
    const path = location.pathname;

    // 1. YouTube Music
    if (host === "music.youtube.com") {
      if (path.startsWith("/playlist")) {
        const plActions =
          document.querySelector("ytmusic-responsive-header-renderer #buttons") ||
          document.querySelector("ytmusic-detail-header-renderer #buttons");
        if (plActions) return { container: plActions, isPlaylist: true };
      }
      const playerRight = document.querySelector("ytmusic-player-bar .right-controls-buttons");
      if (playerRight) return { container: playerRight, isPlaylist: false };
      return null;
    }

    // 2. Κανονικό YouTube — Σελίδα Playlist (/playlist?list=...)
    if (path === "/playlist") {
      const plContainer =
        document.querySelector("yt-page-header-view-model yt-flexible-actions-view-model") ||
        document.querySelector("ytd-playlist-header-renderer .immersive-header-content .metadata-action-bar") ||
        document.querySelector("ytd-playlist-header-renderer #top-level-buttons-computed");
      if (plContainer) return { container: plContainer, isPlaylist: true };
      return null;
    }

    // 3. Κανονικό YouTube — Σελίδα Βίντεο (/watch?v=...)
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

    const desiredLabel = target.isPlaylist ? "Save Playlist" : "Save to Library";

    if (existing) {
      if (existing.parentElement !== target.container) {
        target.container.appendChild(existing);
      }
      const lbl = existing.querySelector(".siphon-btn-label");
      if (lbl && !existing.classList.contains("siphon-saved") && !existing.classList.contains("siphon-loading")) {
        lbl.textContent = desiredLabel;
      }
      existing.dataset.isPlaylist = target.isPlaylist ? "1" : "0";
      return;
    }

    const btn = document.createElement("button");
    btn.id = BTN_ID;
    btn.type = "button";
    btn.className = "siphon-btn";
    btn.title = "Αποθήκευση στο Navidrome μέσω Siphon";
    btn.dataset.isPlaylist = target.isPlaylist ? "1" : "0";
    btn.innerHTML = `${SIPHON_ICON_SVG}<span class="siphon-btn-label">${desiredLabel}</span>`;

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      handleSiphonClick(btn, btn.dataset.isPlaylist === "1");
    });

    target.container.appendChild(btn);
  }

  // Παρακολούθηση SPA πλοήγησης του YouTube & δυναμικής φόρτωσης του DOM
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
