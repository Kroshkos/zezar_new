<script setup lang="ts">
import { onMounted, onUnmounted, ref, computed } from "vue";
type Row = Record<string, any>;
const props = defineProps<{
  api: (p: string, m?: string, b?: unknown) => Promise<any>;
  pid: string;
  members: Row[];
  writable: boolean;
  readonly: boolean;
  labels: Row;
}>();
const emit = defineEmits(["revoked", "refresh"]);
const api = props.api,
  rows = ref<Row[]>([]),
  error = ref(""),
  view = ref<Row>(),
  locationName = ref(""),
  mode = ref("Подключение"),
  changed = ref(false),
  busy = ref(false);
const dialog = ref<HTMLDialogElement>(),
  target = ref<Row>(),
  body = ref(""),
  mentions = ref<string[]>([]),
  reply = ref<Row>(),
  edit = ref<Row>(),
  collision = ref<Row>();
const visible = computed(() => {
  const group = rows.value.filter(
    (r) =>
      r.target_id === target.value?.target_id &&
      r.target_kind === target.value?.target_kind &&
      r.target_field === (target.value?.target_field || null),
  );
  return group
    .filter((x) => !x.parent_comment_id)
    .flatMap((x) => [x, ...group.filter((y) => y.parent_comment_id === x.id)]);
});
function marker(kind: string, id: string, field?: string) {
  return rows.value.filter(
    (x) =>
      x.target_kind === kind &&
      x.target_id === id &&
      x.target_field === (field || null) &&
      !x.deleted_at,
  ).length;
}
function reset() {
  body.value = "";
  mentions.value = [];
  reply.value = edit.value = collision.value = undefined;
}
function discuss(kind: string, id: string, name: string, field?: string) {
  reset();
  error.value = "";
  target.value = {
    plan_id: props.pid,
    target_kind: kind,
    target_id: id,
    target_field: field || null,
  };
  locationName.value = name + (field ? " · " + props.labels[field] : "");
  dialog.value?.showModal();
}
defineExpose({ marker, discuss });
async function reload() {
  const result: Row[] = [];
  for (;;) {
    const page = await api(
      "comments?plan_id=" + props.pid + "&offset=" + result.length,
    );
    result.push(...page.items);
    if (!page.items.length || result.length >= page.total) break;
  }
  rows.value = result;
}
async function action(fn: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await fn();
    await reload();
  } catch (e: any) {
    error.value = e.message;
    if (e.status === 409 && e.details?.current?.body && edit.value)
      collision.value = e.details.current;
  } finally {
    busy.value = false;
  }
}
function submit() {
  action(async () => {
    const fields = { body: body.value, mentions: mentions.value };
    if (edit.value)
      await api("comments/" + edit.value.id, "PATCH", {
        ...fields,
        version: edit.value.version,
      });
    else
      await api("comments", "POST", {
        ...fields,
        ...target.value,
        parent_comment_id: reply.value?.id || null,
      });
    reset();
  });
}
function upload(id: string, e: Event) {
  const input = e.target as HTMLInputElement,
    file = input.files?.[0];
  if (!file) return;
  input.value = "";
  action(async () => {
    await api(
      "comments/" +
        id +
        "/attachments?filename=" +
        encodeURIComponent(file.name),
      "POST",
      file,
    );
  });
}
function remove(prefix: string, r: Row) {
  if (confirm("Удалить выбранное?"))
    action(async () => {
      await api(prefix + "/" + r.id, "DELETE", { version: r.version });
      reset();
    });
}
let ws: WebSocket | undefined,
  sse: EventSource | undefined,
  timer: number,
  stopped = false,
  cursor: string | null | undefined;
function stop() {
  stopped = true;
  clearInterval(timer);
  sse?.close();
  ws?.close();
}
function revoke() {
  if (stopped) return;
  stop();
  rows.value = [];
  dialog.value?.close();
  emit("revoked");
}
function update(e: MessageEvent) {
  const state = JSON.parse(e.data);
  if (cursor !== undefined && state.cursor !== cursor) {
    if (
      !state.action?.startsWith("comment.") &&
      !state.action?.startsWith("attachment.")
    )
      changed.value = true;
    reload().catch(() => revoke());
  }
  cursor = state.cursor;
  view.value = state;
}
const query = "?plan_id=" + props.pid;
async function heartbeat() {
  if (stopped || props.readonly || document.hidden) return;
  try {
    await api("presence", "POST", { plan_id: props.pid });
  } catch (e: any) {
    if ([401, 403, 404, 423].includes(e.status)) revoke();
  }
}
function fallback() {
  if (stopped || sse) return;
  sse = new EventSource("/api/v1/sse" + query);
  sse.onopen = () => {
    mode.value = "SSE";
  };
  sse.onmessage = update;
  sse.addEventListener("revoked", revoke);
  sse.onerror = () => {
    mode.value = "Восстановление связи";
    if (sse?.readyState === EventSource.CLOSED) revoke();
  };
}
onMounted(async () => {
  await heartbeat();
  if (stopped) return;
  timer = window.setInterval(heartbeat, 12000);
  try {
    ws = new WebSocket("wss://" + location.host + "/api/v1/ws" + query);
    ws.onopen = () => {
      mode.value = "WebSocket";
    };
    ws.onmessage = update;
    ws.onclose = (e) => {
      if ([4401, 4403, 4404, 4423].includes(e.code)) revoke();
      else fallback();
    };
  } catch {
    fallback();
  }
  try {
    await reload();
  } catch (e: any) {
    error.value = e.message;
  }
});
onUnmounted(stop);
</script>
<template>
  <div class="presence">
    <small>{{ mode }}</small> · Смотрят {{ view?.count || 0 }}
    <span v-if="view?.viewers?.length">· {{ view.viewers.join(", ") }}</span>
    <button
      v-if="changed"
      @click="
        changed = false;
        emit('refresh');
      "
    >
      Есть изменения · обновить план
    </button>
  </div>
  <dialog ref="dialog" aria-label="Обсуждение">
    <button class="close" @click="dialog?.close()">Закрыть</button>
    <h2>Обсуждение</h2>
    <p>{{ locationName }}</p>
    <p aria-live="polite" v-if="!visible.length">
      Здесь пока нет комментариев.
    </p>
    <article
      v-for="r in visible"
      :key="r.id"
      :class="{ reply: r.parent_comment_id }"
    >
      <small v-if="!r.deleted_at"
        >{{ r.author }} · {{ new Date(r.created / 1e6).toLocaleString("ru") }}
        {{ r.edited_at ? " · изменено" : "" }}</small
      >
      <p class="text">{{ r.body }}</p>
      <span v-for="id in r.mentions" :key="id">
        @{{
          members.find((x) => x.account_id === id)?.display_name || "участник"
        }}
      </span>
      <div v-for="f in r.attachments" :key="f.id">
        <img
          v-if="f.mime.startsWith('image/')"
          :src="'/api/v1/attachments/' + f.id + '?preview=true'"
          :alt="f.filename"
        />
        <a :href="'/api/v1/attachments/' + f.id" download>{{ f.filename }}</a>
        <button v-if="r.can_delete" @click="remove('attachments', f)">
          Удалить файл
        </button>
      </div>
      <div class="actions">
        <button
          v-if="writable && !r.deleted_at && !r.parent_comment_id"
          @click="
            reset();
            reply = r;
          "
        >
          Ответить
        </button>
        <button
          v-if="r.can_edit"
          @click="
            reset();
            edit = r;
            body = r.body;
            mentions = [...r.mentions];
          "
        >
          Править
        </button>
        <button v-if="r.can_delete" @click="remove('comments', r)">
          Удалить комментарий
        </button>
        <label v-if="r.can_edit"
          >Приложить файл до 10 МБ
          <input
            type="file"
            accept="image/jpeg,image/png,image/webp,application/pdf"
            @change="upload(r.id, $event)"
        /></label>
      </div>
    </article>
    <p v-if="error" role="alert">{{ error }}</p>
    <form v-if="writable" @submit.prevent="submit">
      <p v-if="reply || edit">
        {{ reply ? "Ответ для " + reply.author : "Правка комментария" }}
        <button type="button" @click="reset">Отмена</button>
      </p>
      <textarea
        v-model.trim="body"
        aria-label="Комментарий"
        rows="3"
        placeholder="Напишите комментарий"
        required
      ></textarea>
      <details v-if="members.length">
        <summary>@ Упомянуть участника</summary>
        <label v-for="m in members" :key="m.account_id"
          ><input type="checkbox" v-model="mentions" :value="m.account_id" />{{
            m.display_name
          }}</label
        >
      </details>
      <div v-if="collision">
        Текущий текст · {{ collision.body
        }}<button
          type="button"
          @click="
            edit = collision;
            collision = undefined;
          "
        >
          Оставить мою правку</button
        ><button
          type="button"
          @click="
            reset();
            action(async () => {});
          "
        >
          Загрузить текущий текст
        </button>
      </div>
      <button class="primary" :disabled="busy || !!collision">
        {{ edit ? "Сохранить комментарий" : "Отправить" }}
      </button>
    </form>
  </dialog>
</template>
<style scoped>
.close {
  float: right;
}
.presence {
  margin-top: 1rem;
  color: #38574c;
}
dialog {
  width: min(94vw, 640px);
  border: 0;
  color: inherit;
  border-radius: 16px;
  overflow-wrap: anywhere;
}
dialog::backdrop {
  background: #0c302dbb;
}
textarea {
  width: 100%;
  padding: 0.7rem;
  font: inherit;
  border-radius: 8px;
}
.actions {
  display: flex;
  gap: 0.4rem;
  flex-wrap: wrap;
}
.actions button,
.actions input {
  font-size: 0.87rem;
  padding: 0.4rem;
}
.text {
  white-space: pre-wrap;
}
.reply {
  margin-left: 1.4rem;
  border-left: 4px solid #27826a;
}
label {
  display: block;
  max-width: 100%;
}
img {
  display: block;
  max-width: 100%;
  max-height: 180px;
}
details {
  width: 100%;
  margin: 0;
}
article {
  padding: 0.8rem;
}
</style>
