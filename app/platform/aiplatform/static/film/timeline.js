// Линейный таймлайн без DOM. Масштаб — число пикселей в секунде.
export const LINE_OFFSET = 0.15; // film/model.py
export const DEFAULT_ZOOM = 72;
export const toPixels = (seconds, zoom = DEFAULT_ZOOM) => Math.round(seconds * zoom);
export const toSeconds = (pixels, zoom = DEFAULT_ZOOM) => pixels / zoom;

const time = (value) => Math.round(value * 1e6) / 1e6;
export const duration = (shots) => time(shots.reduce((sum, s) => sum + s.duration_s, 0));
export const activeTake = (shot) => shot.takes?.find((t) => t.id === shot.active_take);
export const lineOffset = (shot) => LINE_OFFSET - (activeTake(shot)?.mode === "a2v" ? shot.trim_start_s : 0);

export function selectedShot(shots, id, previousIndex) {
  return shots.find((s) => s.id === id) || shots[Math.max(0, Math.min(previousIndex, shots.length - 1))];
}

// Округляем границы, а не ширины: последний пиксель всегда на конце фильма.
export function layout(shots, zoom = DEFAULT_ZOOM) {
  let elapsed = 0;
  return shots.map(({ id, duration_s }) => {
    const start_s = time(elapsed);
    elapsed += duration_s;
    const end_s = time(elapsed);
    const x = toPixels(start_s, zoom);
    return { id, start_s, end_s, x, w: toPixels(end_s, zoom) - x };
  });
}

// Возврат в ту же сцену после другой даёт отдельную подпись.
export function sceneGroups(shots, spans) {
  const groups = [];
  shots.forEach(({ scene_id }, i) => {
    const { x, w } = spans[i];
    const last = groups.at(-1);
    if (last && last.scene_id === scene_id) last.w += w;
    else groups.push({ scene_id, x, w });
  });
  return groups;
}

// До озвучки показываем реплику на всю доступную длину с отступами.
export function linePositions(shots, zoom = DEFAULT_ZOOM) {
  const spans = layout(shots, zoom);
  return shots.flatMap((shot, i) => {
    if (!shot.line) return [];
    const offset = shot.audio ? lineOffset(shot) : LINE_OFFSET;
    const start_s = time(spans[i].start_s + Math.max(0, offset));
    const end_s = time(spans[i].start_s + offset + (shot.audio?.duration_s ?? shot.duration_s - 2 * LINE_OFFSET));
    if (end_s <= start_s) return [];
    const x = toPixels(start_s, zoom);
    return [{ id: shot.id, line: shot.line, start_s, end_s, x, w: toPixels(end_s, zoom) - x }];
  });
}

export function shotAt(spans, t) {
  return spans.find((s) => s.start_s <= t && t < s.end_s) ?? null;
}

// toIndex — позиция в готовом порядке, включая перенос в самый конец.
export function move(order, id, toIndex) {
  const result = [...order];
  const from = result.indexOf(id);
  if (from < 0) return result;
  result.splice(from, 1);
  result.splice(Math.max(0, toIndex), 0, id);
  return result;
}
