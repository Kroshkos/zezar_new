<script setup lang="ts">
import { ref } from "vue";
type Row = Record<string, any>;
const props = defineProps<{
  api: (s: string) => Promise<any>;
  wid: string;
  members: Row[];
  labels: Row;
}>();
const rows = ref<Row[]>([]),
  offset = ref(0),
  total = ref(0),
  actor = ref(""),
  kind = ref(""),
  error = ref("");
const names: Row = {
  plan: "План",
  plan_item: "Элемент",
  issue: "Риск",
  comment: "Комментарий",
  create: "Создание",
  update: "Изменение",
  delete: "Удаление",
  dependencies: "Изменение зависимостей",
  coverage: "Изменение покрытия",
  "comment.create": "Новый комментарий",
  "comment.edit": "Правка комментария",
  "comment.delete": "Модерация комментария",
  "attachment.upload": "Файл добавлен",
  "attachment.delete": "Файл удалён",
};
async function load(start = 0) {
  error.value = "";
  try {
    const q = new URLSearchParams({ limit: "10", offset: String(start) });
    if (actor.value) q.set("actor_id", actor.value);
    if (kind.value) q.set("target_kind", kind.value);
    const data = await props.api("workspaces/" + props.wid + "/activity?" + q);
    rows.value = data.items;
    offset.value = start;
    total.value = data.total;
  } catch (e: any) {
    error.value = e.message;
    rows.value = [];
  }
}
function value(v: any) {
  return Array.isArray(v) ? v.join(", ") || "—" : (props.labels[v] ?? v ?? "—");
}
</script>
<template>
  <details @toggle="($event.target as HTMLDetailsElement).open && load()">
    <summary>Лента пространства</summary>
    <form @submit.prevent="load()">
      <select aria-label="Тип сущности" v-model="kind">
        <option value="">Все сущности</option>
        <option
          v-for="k in ['plan', 'plan_item', 'issue', 'comment']"
          :key="k"
          :value="k"
        >
          {{ names[k] }}
        </option>
      </select>
      <select
        v-if="members.length"
        aria-label="Автор изменения"
        v-model="actor"
      >
        <option value="">Все авторы</option>
        <option v-for="m in members" :key="m.account_id" :value="m.account_id">
          {{ m.display_name }}
        </option>
      </select>
      <button>Показать</button>
    </form>
    <p role="alert" v-if="error">{{ error }}</p>
    <p v-if="!rows.length">Нет событий</p>
    <article v-for="r in rows" :key="r.id">
      <small
        >{{ new Date(r.created / 1e6).toLocaleString("ru") }} ·
        {{ r.author || "Участник" }}</small
      >
      <div>{{ names[r.target_kind] }} · {{ names[r.action] }}</div>
      <div v-for="(v, k) in r.after_json" :key="k">
        {{ labels[k] || k }} · {{ value(r.before_json[k]) }} → {{ value(v) }}
      </div>
    </article>
    <button v-if="offset" @click="load(offset - 10)">Назад</button>
    <button v-if="offset + 10 < total" @click="load(offset + 10)">Далее</button>
  </details>
</template>
