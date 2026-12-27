// Аниматик живёт между обновлениями проекта. Часы общие для картинки, звука и курсора.
import { fill, h, icon, iconButton, toast } from "/ui.js";
import { activeTake, layout, lineOffset, shotAt } from "./timeline.js";

export { activeTake };
export const musicVolume = (speaking) => speaking ? 0.12 : 0.35;
export const frameUrl = (shot) => shot.frame_url && `${shot.frame_url}?v=${shot.frame.id}`;
export const lineUrl = (shot) => shot.line_url && `${shot.line_url}?v=${shot.audio.job_id}`;

function clock(t) {
  const tenths = Math.floor(t * 10);
  return `${Math.floor(tenths / 600)}:${String(Math.floor(tenths / 10) % 60).padStart(2, "0")}.${tenths % 10}`;
}

const mediaKey = (shot) => [shot.id, activeTake(shot)?.video_url || frameUrl(shot), lineUrl(shot)].join("|");

// Держим только текущий шот и следующий. При переходе используем уже загруженные элементы.
function prepare(shot, cached) {
  if (!shot) return null;
  const key = mediaKey(shot);
  if (cached?.key === key) return cached;
  const take = activeTake(shot);
  const src = take?.video_url || frameUrl(shot);
  const voice = lineUrl(shot);
  const video = take && h("video", { src, playsinline: true, preload: "auto", poster: take.thumb_url });
  if (video) video.muted = true;
  const visual = video || (src ? h("img", { src, alt: "Кадр шота" }) : h("span", { class: "chip" }, "У шота пока нет кадра"));
  return { key, visual, video, audio: voice && h("audio", { src: voice, preload: "auto" }) };
}

function play(media) {
  media.play().catch((err) => {
    if (err.name !== "AbortError") toast(`Не удалось воспроизвести медиа. ${err.message}`, "danger");
  });
}

export function createPlayer(onTime, select) {
  let shots = [], spans = [], total = 0;
  let current = null, next = null, music = null;
  let index = -1, position = 0, origin = 0, animation = 0;
  let playing = false, speaking = false;

  const screen = h("div", { class: "screen" });
  const readout = h("output", { class: "timecode" });
  const toggle = h("button", { type: "button", class: "btn btn--secondary btn--sm", onclick: () => playing ? pause() : start() });
  const back = iconButton("prev", "Предыдущий шот", { onclick: () => select(shots[index - 1].id) });
  const forward = iconButton("next", "Следующий шот", { onclick: () => select(shots[index + 1].id) });
  const seek = h("input", { type: "range", min: 0, step: "any", "aria-label": "Позиция в фильме", oninput: () => jump(Number(seek.value)) });
  const node = h("section", { class: "panel list", "aria-label": "Просмотр фильма" },
    screen, h("div", { class: "toolbar" }, back, toggle, forward, seek, readout));

  function stopShot() {
    current?.video?.pause();
    current?.audio?.pause();
    speaking = false;
  }

  function pause() {
    playing = false;
    cancelAnimationFrame(animation);
    stopShot();
    music?.pause();
    fill(toggle, icon("play"), "Смотреть");
  }

  function syncMusic() {
    if (!music) return;
    music.currentTime = music.duration ? position % music.duration : position;
    if (playing && music.paused) play(music);
  }

  function show(i) {
    stopShot();
    current = prepare(shots[i], i === index + 1 ? next : current);
    index = i;
    next = prepare(shots[i + 1], next);
    if (screen.firstChild !== current?.visual) fill(screen, current?.visual);
    back.disabled = index <= 0;
    forward.disabled = index >= shots.length - 1;
    if (!current) return;
    const offset = position - spans[index].start_s;
    if (current.video) {
      current.video.currentTime = shots[index].trim_start_s + offset;
      if (playing) play(current.video);
    }
  }

  function draw(follow = playing) {
    if (current?.audio && playing && !speaking) {
      const offset = position - spans[index].start_s - lineOffset(shots[index]);
      if (offset >= 0 && offset < shots[index].audio.duration_s) {
        speaking = true;
        current.audio.currentTime = offset;
        play(current.audio);
      }
    }
    if (music) {
      const volume = musicVolume(speaking && !current.audio.paused && !current.audio.ended);
      if (music.volume !== volume) music.volume = volume;
    }
    seek.value = position;
    const label = `${clock(position)} / ${clock(total)}`;
    if (readout.value !== label) readout.value = label;
    onTime(position, follow);
  }

  function tick() {
    position = Math.min(total, (performance.now() - origin) / 1000);
    if (position >= total) pause();
    else {
      if (position >= spans[index].end_s) show(spans.indexOf(shotAt(spans, position)));
      animation = requestAnimationFrame(tick);
    }
    draw(true);
  }

  function jump(t) {
    position = Math.min(t, total);
    origin = performance.now() - position * 1000;
    if (position === total) pause();
    show(position === total ? shots.length - 1 : spans.indexOf(shotAt(spans, position)));
    syncMusic();
    draw(true);
  }

  function start() {
    playing = true;
    fill(toggle, "Пауза");
    jump(position >= total ? 0 : position);
    animation = requestAnimationFrame(tick);
  }

  function goTo(id) {
    jump(spans.find((s) => s.id === id).start_s);
  }

  function update(project, musicUrl, neighbor) {
    const previous = spans[index];
    const trim = shots[index]?.trim_start_s;
    shots = project.shots;
    spans = layout(shots);
    total = spans.at(-1)?.end_s || 0;
    node.hidden = !shots.length;
    seek.max = total;
    screen.style.aspectRatio = project.aspect.replace(":", " / ");
    if (music?.getAttribute("src") !== (musicUrl || undefined)) {
      music?.pause();
      music = musicUrl ? h("audio", { src: musicUrl, loop: true, preload: "auto", onloadedmetadata: syncMusic }) : null;
      if (music) music.volume = musicVolume(false);
      syncMusic();
    }
    // Опрос очереди не прерывает просмотр. При перестановке остаёмся внутри того же шота.
    const here = spans.find((s) => s.id === previous?.id);
    if (neighbor) {
      goTo(neighbor);
    } else if (!here || here.start_s !== previous.start_s || here.end_s !== previous.end_s ||
        shots[index]?.id !== here.id || shots[index].trim_start_s !== trim || mediaKey(shots[index]) !== current.key) {
      jump(here ? Math.min(here.end_s, here.start_s + position - previous.start_s) : 0);
    } else {
      next = prepare(shots[index + 1], next);
      forward.disabled = index >= shots.length - 1;
      draw();
    }
  }

  pause();
  return { node, update, pause, goTo };
}
