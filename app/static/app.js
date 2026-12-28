(() => {
  const state = {
    settings: {},
    demo: null,
    selectedPlayer: null,
    highlights: [],
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function showToast(msg, isError = false) {
    const el = $("toast");
    el.textContent = msg;
    el.style.borderColor = isError ? "#ef4444" : "#f59e0b";
    el.classList.remove("hidden");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => el.classList.add("hidden"), 3500);
  }

  function goStep(step) {
    document.querySelectorAll(".screen").forEach((s) => s.classList.remove("active"));
    document.querySelectorAll(".step").forEach((b) => b.classList.remove("active"));
    $(`screen-${step}`).classList.add("active");
    document.querySelector(`.step[data-step="${step}"]`).classList.add("active");
    if (step === 3) updateExportSummary();
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, opts);
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const body = await res.json();
        detail = body.detail || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return res.json();
  }

  function applySettingsToUi(s) {
    if (s.kill_window_sec) $("kill-window").value = s.kill_window_sec;
    if (s.batch_min_threshold) $("batch-threshold").value = s.batch_min_threshold;
    if (s.aspect_mode) $("aspect-mode").value = s.aspect_mode;
    if (s.input_width && s.input_height) {
      const val = `${s.input_width}x${s.input_height}`;
      const sel = $("input-res");
      if ([...sel.options].some((o) => o.value === val)) sel.value = val;
    }
    $("cs2-path").value = s.cs2_path || "";
    $("cs2-csgo-dir").value = s.cs2_csgo_dir || "";
    $("cs2-cfg-dir").value = s.cs2_cfg_dir || "";
    $("use-nvenc").checked = s.use_nvenc !== false;
    $("show-badge").checked = Boolean(s.show_overlay_badge);

    $("fx-hide-hud").checked = Boolean(s.fx_hide_hud);
    $("fx-speedramp").checked = Boolean(s.fx_speedramp);
    $("sr-thresh").value = s.speedramp_threshold_sec ?? 2.2;
    $("sr-thresh-val").textContent = $("sr-thresh").value;
    $("sr-factor").value = s.speedramp_factor ?? 3.0;
    $("sr-factor-val").textContent = $("sr-factor").value;
    $("fx-micro-zoom").checked = Boolean(s.fx_micro_zoom);
    $("fx-music").checked = Boolean(s.fx_music);
    $("music-path").value = s.music_path || "";
    $("music-vol").value = s.music_volume ?? 0.25;
    $("music-vol-val").textContent = $("music-vol").value;
    $("music-ducking").checked = s.music_ducking !== false;
    $("fx-killfeed-crop").checked = Boolean(s.fx_killfeed_crop);
    $("fx-color-grade").checked = Boolean(s.fx_color_grade);
    $("fx-fade").checked = Boolean(s.fx_fade);
    $("fx-concat-montage").checked = Boolean(s.fx_concat_montage);
    $("keep-raw-mkv").checked = Boolean(s.keep_raw_mkv);
    $("fx-generate-cover").checked = Boolean(s.fx_generate_cover);
  }

  async function init() {
    try {
      state.settings = await api("/api/settings");
      applySettingsToUi(state.settings);
    } catch (_) {}

    try {
      const ff = await api("/api/ffmpeg-status");
      const pill = $("ffmpeg-pill");
      if (ff.found) {
        pill.textContent = `ffmpeg: ${ff.recommended_encoder}`;
        pill.className = "pill ok";
      } else {
        pill.textContent = "ffmpeg не найден (режим .cfg/.vdm)";
        pill.className = "pill warn";
      }
    } catch (_) {
      $("ffmpeg-pill").textContent = "ffmpeg: ошибка проверки";
    }
  }

  function renderPlayers(demo) {
    state.demo = demo;
    $("demo-title").textContent = `${demo.map_name} — ${demo.file_name}`;
    $("demo-meta").textContent =
      `Раундов: ${demo.total_rounds} • Фрагов: ${demo.total_kills} • Игроков: ${demo.players.length}`;
    $("players-panel").classList.remove("hidden");

    const grid = $("players-grid");
    grid.innerHTML = "";
    state.selectedPlayer = null;
    $("goto-highlights-btn").disabled = true;

    const savedSid = state.settings.last_steamid64 || "";
    demo.players.forEach((p) => {
      const card = document.createElement("div");
      card.className = "player-card";
      card.innerHTML = `
        <div>
          <div class="player-name">${escapeHtml(p.name)}</div>
          <div class="player-sid">${escapeHtml(p.steamid || "bot/unknown")}</div>
        </div>
        <div class="player-kills">${p.kills}K</div>
      `;
      card.addEventListener("click", () => {
        grid.querySelectorAll(".player-card").forEach((c) => c.classList.remove("selected"));
        card.classList.add("selected");
        state.selectedPlayer = p;
        $("goto-highlights-btn").disabled = false;
      });
      grid.appendChild(card);

      if (savedSid && p.steamid === savedSid) {
        card.click();
      }
    });
  }

  async function uploadDemoFile(file) {
    if (!file) return;
    showToast(`Разбор ${file.name}…`);
    const fd = new FormData();
    fd.append("file", file);
    try {
      const demo = await api("/api/upload-demo", { method: "POST", body: fd });
      renderPlayers(demo);
      showToast(`Готово: ${demo.map_name} (${demo.players.length} игроков)`);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  async function loadHighlights() {
    if (!state.demo || !state.selectedPlayer) return;
    const payload = {
      demo_id: state.demo.id,
      steamid64: state.selectedPlayer.steamid,
      player_name: state.selectedPlayer.name,
      kill_window_sec: Number($("kill-window").value) || 12,
      weapon_filter: $("weapon-filter").value,
    };
    try {
      const data = await api("/api/highlights", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.highlights = data.highlights || [];
      $("nav-step-2").disabled = false;
      $("nav-step-3").disabled = false;
      renderHighlights(data);
      goStep(2);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function renderHighlights(data) {
    $("highlights-summary").textContent =
      `Игрок: ${state.selectedPlayer.name} • Карта: ${data.map_name} • Найдено: ${data.count}`;
    const list = $("highlights-list");
    list.innerHTML = "";

    if (!state.highlights.length) {
      list.innerHTML = `<div class="card meta">По выбранным фильтрам моменты не найдены. Попробуйте расширить окно или выбрать «Все» оружия.</div>`;
      return;
    }

    state.highlights.forEach((h) => {
      const row = document.createElement("div");
      row.className = "clip-card";
      const tagsHtml = (h.tags || []).map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join("");
      row.innerHTML = `
        <input type="checkbox" ${h.selected ? "checked" : ""} />
        <div class="clip-label">${escapeHtml(h.label)}</div>
        <div>
          <div class="clip-title">Раунд ${h.round} ${h.score_text ? `• ${escapeHtml(h.score_text)}` : ""} • ${escapeHtml(h.primary_weapon)}</div>
          <div class="clip-sub">${escapeHtml(h.map_name)} • ${h.duration_sec} сек • тик ${h.start_tick} → ${h.end_tick}</div>
          <div class="tags">${tagsHtml}</div>
        </div>
        <button class="btn secondary copy-btn">Копировать tick</button>
      `;
      const cb = row.querySelector('input[type="checkbox"]');
      cb.addEventListener("change", () => {
        h.selected = cb.checked;
        updateExportSummary();
      });
      row.querySelector(".copy-btn").addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(h.gototick_cmd);
          showToast(`Скопировано: ${h.gototick_cmd}`);
        } catch (_) {
          showToast(h.gototick_cmd);
        }
      });
      list.appendChild(row);
    });
  }

  function getExportPayload() {
    const [w, h] = $("input-res").value.split("x").map(Number);
    return {
      demo_id: state.demo?.id || "",
      steamid64: state.selectedPlayer?.steamid || "",
      player_name: state.selectedPlayer?.name || "",
      clips: state.highlights,
      aspect_mode: $("aspect-mode").value,
      input_width: w || 1920,
      input_height: h || 1080,
      fps: 60,
      use_nvenc: $("use-nvenc").checked,
      show_overlay_badge: $("show-badge").checked,
      cs2_path: $("cs2-path").value.trim(),
      cs2_csgo_dir: $("cs2-csgo-dir").value.trim(),
      cs2_cfg_dir: $("cs2-cfg-dir").value.trim(),
      fx_hide_hud: $("fx-hide-hud").checked,
      fx_speedramp: $("fx-speedramp").checked,
      speedramp_threshold_sec: Number($("sr-thresh").value) || 2.2,
      speedramp_factor: Number($("sr-factor").value) || 3.0,
      fx_micro_zoom: $("fx-micro-zoom").checked,
      fx_music: $("fx-music").checked,
      music_path: $("music-path").value.trim(),
      music_volume: Number($("music-vol").value) || 0.25,
      music_ducking: $("music-ducking").checked,
      fx_killfeed_crop: $("fx-killfeed-crop").checked,
      fx_color_grade: $("fx-color-grade").checked,
      fx_fade: $("fx-fade").checked,
      fx_concat_montage: $("fx-concat-montage").checked,
      fx_generate_cover: $("fx-generate-cover").checked,
      keep_raw_mkv: $("keep-raw-mkv").checked,
    };
  }

  function updateExportSummary() {
    const count = state.highlights.filter((h) => h.selected).length;
    $("export-summary").textContent = `Выбрано клипов: ${count} из ${state.highlights.length}`;
  }

  function startStatusPolling() {
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = setInterval(async () => {
      try {
        const st = await api("/api/record/status");
        const parts = [`Статус: ${st.message}`];
        if (st.clip_total > 0) parts.push(`Клип: ${st.clip_index}/${st.clip_total}`);
        if (st.file_size_mb > 0) parts.push(`Размер: ${st.file_size_mb} МБ`);
        if (st.audio_warning) parts.push(st.audio_warning);
        $("rec-status").textContent = parts.join(" • ");
        if (st.status !== "running") {
          clearInterval(state.pollTimer);
          state.pollTimer = null;
        }
      } catch (_) {}
    }, 1500);
  }

  function escapeHtml(s) {
    return String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // Presets (just toggle checkboxes — user can tweak any afterward)
  $("preset-clean").addEventListener("click", () => {
    $("fx-hide-hud").checked = false;
    $("fx-speedramp").checked = false;
    $("fx-micro-zoom").checked = false;
    $("fx-music").checked = false;
    $("fx-killfeed-crop").checked = false;
    $("show-badge").checked = false;
    $("fx-color-grade").checked = false;
    $("fx-fade").checked = false;
    $("fx-concat-montage").checked = false;
    $("fx-generate-cover").checked = false;
    showToast("Пресет «Чистый fragmovie»: все эффекты выключены");
  });

  $("preset-tiktok").addEventListener("click", () => {
    $("aspect-mode").value = "9:16";
    $("fx-hide-hud").checked = true;
    $("fx-speedramp").checked = true;
    $("fx-micro-zoom").checked = true;
    $("fx-killfeed-crop").checked = true;
    $("show-badge").checked = true;
    $("fx-color-grade").checked = true;
    $("fx-fade").checked = true;
    $("fx-generate-cover").checked = true;
    showToast("Пресет «TikTok / Shorts» применён");
  });

  $("preset-cinema").addEventListener("click", () => {
    $("aspect-mode").value = "16:9";
    $("fx-hide-hud").checked = true;
    $("fx-speedramp").checked = false;
    $("fx-micro-zoom").checked = false;
    $("fx-killfeed-crop").checked = false;
    $("show-badge").checked = false;
    $("fx-color-grade").checked = true;
    $("fx-fade").checked = true;
    $("fx-concat-montage").checked = true;
    showToast("Пресет «Кино 16:9» применён");
  });

  // Sliders live labels
  $("sr-thresh").addEventListener("input", (e) => {
    $("sr-thresh-val").textContent = e.target.value;
  });
  $("sr-factor").addEventListener("input", (e) => {
    $("sr-factor-val").textContent = e.target.value;
  });
  $("music-vol").addEventListener("input", (e) => {
    $("music-vol-val").textContent = e.target.value;
  });

  // Events
  const dz = $("dropzone");
  const fileInput = $("file-input");
  dz.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", (e) => uploadDemoFile(e.target.files[0]));
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("dragover");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    uploadDemoFile(e.dataTransfer.files[0]);
  });

  $("scan-folder-btn").addEventListener("click", async () => {
    const folderPath = $("folder-input").value.trim();
    if (!folderPath) return;
    try {
      const data = await api("/api/scan-folder", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder_path: folderPath }),
      });
      $("folder-results").classList.remove("hidden");
      const list = $("folder-list");
      list.innerHTML = "";
      (data.demos || []).forEach((d) => {
        const item = document.createElement("div");
        item.className = "list-item";
        item.innerHTML = `
          <div><strong>${escapeHtml(d.file_name)}</strong> <span class="meta">${escapeHtml(d.map_name)} • ${d.total_kills} фрагов</span></div>
          <button class="btn secondary">Открыть</button>
        `;
        item.querySelector("button").addEventListener("click", async () => {
          try {
            const loaded = await api("/api/load-demo", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ demo_path: d.source_path }),
            });
            renderPlayers(loaded);
          } catch (err) {
            showToast(err.message, true);
          }
        });
        list.appendChild(item);
      });
      const errBox = $("folder-errors");
      if (data.errors && data.errors.length) {
        errBox.textContent = data.errors.join("\n");
        errBox.classList.remove("hidden");
      } else {
        errBox.classList.add("hidden");
      }
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("detect-cs2-btn").addEventListener("click", async () => {
    try {
      const p = await api("/api/cs2-paths");
      $("cs2-path").value = p.cs2_path || "";
      $("cs2-csgo-dir").value = p.cs2_csgo_dir || "";
      $("cs2-cfg-dir").value = p.cs2_cfg_dir || "";
      showToast(p.found === "true" ? "CS2 найдена через Steam!" : "CS2 не найдена — подставлены пути по умолчанию");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("open-output-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/open-output", { method: "POST" });
      showToast(res.ok ? `Открыто: ${res.path}` : `Папка: ${res.path}`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("goto-highlights-btn").addEventListener("click", loadHighlights);
  $("refresh-highlights-btn").addEventListener("click", loadHighlights);
  $("weapon-filter").addEventListener("change", loadHighlights);
  $("select-all-btn").addEventListener("click", () => {
    const allSelected = state.highlights.every((h) => h.selected);
    state.highlights.forEach((h) => (h.selected = !allSelected));
    document.querySelectorAll('#highlights-list input[type="checkbox"]').forEach((cb) => {
      cb.checked = !allSelected;
    });
    updateExportSummary();
  });

  document.querySelectorAll(".step").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!btn.disabled) goStep(Number(btn.dataset.step));
    });
  });
  document.querySelectorAll("[data-go-step]").forEach((btn) => {
    btn.addEventListener("click", () => goStep(Number(btn.dataset.goStep)));
  });

  $("export-cfg-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/export/cfg", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getExportPayload()),
      });
      const pre = $("export-preview");
      pre.textContent = res.content;
      pre.classList.remove("hidden");
      showToast(`Сохранено: ${res.path}`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("export-vdm-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/export/vdm", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getExportPayload()),
      });
      const pre = $("export-preview");
      pre.textContent = res.content;
      pre.classList.remove("hidden");
      showToast(`Сохранено: ${res.path}`);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("gen-ffmpeg-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/export/ffmpeg-plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getExportPayload()),
      });
      const pre = $("ffmpeg-preview");
      pre.textContent = res.commands.map((c) => `# ${c.output_file}\n${c.command}`).join("\n\n") || "Нет выбранных клипов.";
      pre.classList.remove("hidden");
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("start-rec-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/record/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(getExportPayload()),
      });
      $("rec-status").textContent = `Статус: ${res.message}`;
      showToast(res.message);
      startStatusPolling();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("stop-rec-btn").addEventListener("click", async () => {
    try {
      const res = await api("/api/record/stop", { method: "POST" });
      $("rec-status").textContent = `Статус: ${res.message}`;
      showToast(res.message);
    } catch (err) {
      showToast(err.message, true);
    }
  });

  init();
})();
