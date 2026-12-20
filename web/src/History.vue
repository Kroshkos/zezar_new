<script setup lang="ts">
import { ref, onMounted } from "vue";
type Row = Record<string, any>;
const props = defineProps<{
  api: (s: string, m?: string, b?: unknown) => Promise<any>;
  plan: Row;
  write: boolean;
  exportable: boolean;
  budget: boolean;
  wid: string;
}>();
const emit = defineEmits(["reload", "close"]);
const rows = ref<Row[]>([]),
  name = ref(""),
  error = ref(""),
  msg = ref(""),
  selected = ref(""),
  left = ref(""),
  right = ref(""),
  diff = ref<Row[]>([]),
  preview = ref<Row>(),
  target = ref(""),
  spaces = ref<Row[]>([]);
const base = () => "plans/" + props.plan.id;
async function run(fn: () => Promise<void>) {
  error.value = "";
  msg.value = "";
  try {
    await fn();
  } catch (e: any) {
    error.value = e.message;
  }
}
async function load() {
  rows.value = (await props.api(base() + "/versions?limit=100")).items;
}
function save(action: string) {
  run(async () => {
    await props.api(base() + action, "POST", {
      name: name.value,
      version: props.plan.version,
      revision: props.plan.revision,
    });
    name.value = "";
    await load();
    emit("reload");
    msg.value = "Сохранено";
  });
}
function move(action: string) {
  if (
    confirm(
      action === "move" ? "Перенести план и историю?" : "Создать копию плана?",
    )
  )
    run(async () => {
      await props.api(base() + "/" + action, "POST", {
        workspace_id: target.value,
        version: props.plan.version,
        revision: props.plan.revision,
      });
      emit("close");
    });
}
onMounted(() =>
  run(async () => {
    await load();
    if (props.write)
      spaces.value = (await props.api("workspaces?limit=100")).items.filter(
        (x: Row) =>
          x.status === "active" && x.permissions.includes("members:write"),
      );
  }),
);
</script>
<template>
  <details>
    <summary>Версии и baseline</summary>
    <p role="alert" v-if="error">{{ error }}</p>
    <p aria-live="polite">{{ msg }}</p>
    <form v-if="write" @submit.prevent="save('/versions')">
      <input
        v-model.trim="name"
        required
        placeholder="Название версии"
        aria-label="Название версии"
      /><button>Сохранить версию</button
      ><button type="button" :disabled="!name" @click="save('/approve')">
        Утвердить baseline
      </button>
    </form>
    <p v-if="!rows.length">Версий пока нет</p>
    <article v-for="r in rows" :key="r.id">
      <b>{{ r.name }}</b> ·
      {{ new Date(r.created_at / 1e6).toLocaleString("ru") }}
      <span v-if="r.id === plan.active_version_id"> · Текущий baseline</span>
      <button
        @click="
          run(async () => {
            selected = r.id;
            preview = (await api(base() + '/versions/' + r.id)).snapshot;
          })
        "
      >
        Просмотреть
      </button>
    </article>
    <section v-if="preview">
      <h2>{{ preview.plan.name }}</h2>
      <p>{{ preview.plan.goal }}</p>
      <p>
        {{ preview.items.length }} элементов ·
        {{ preview.issues.length }} рисков
      </p>
      <div v-for="x in preview.items" :key="x.id">
        {{ x.name }} · {{ x.start || "—" }} — {{ x.end || "—" }}
        <span v-if="budget && x.cost_plan !== undefined">
          · {{ x.cost_plan }} коп.</span
        >
      </div>
      <button
        v-if="write"
        :disabled="!name"
        @click="save('/versions/' + selected + '/rollback')"
      >
        Откатить в новую версию с указанным названием
      </button>
    </section>
    <form
      @submit.prevent="
        run(async () => {
          diff = (
            await api(
              base() + '/versions/diff?left=' + left + '&right=' + right,
            )
          ).changes;
        })
      "
    >
      <label
        >Из
        <select v-model="left" required>
          <option v-for="r in rows" :key="r.id" :value="r.id">
            {{ r.name }}
          </option>
        </select></label
      >
      <label
        >В
        <select v-model="right" required>
          <option v-for="r in rows" :key="r.id" :value="r.id">
            {{ r.name }}
          </option>
        </select></label
      ><button>Сравнить</button>
    </form>
    <article v-for="r in diff" :key="r.kind + r.entity_id">
      <div v-for="(v, k) in r.fields" :key="k">
        {{ k }} · {{ v.before ?? "—" }} → {{ v.after ?? "—" }}
      </div>
    </article>
  </details>
  <div v-if="exportable" class="exports">
    <a
      v-for="ext in ['json', 'xlsx', 'pdf']"
      :key="ext"
      :href="'/api/v1/' + base() + '/export.' + ext"
      download
      >{{ ext.toUpperCase() }}</a
    >
  </div>
  <details v-if="write">
    <summary>Копирование и перенос</summary>
    <select v-model="target" aria-label="Целевое пространство">
      <option value="">Выберите пространство</option>
      <option v-for="s in spaces" :key="s.id" :value="s.id">
        {{ s.name }}
      </option>
    </select>
    <button :disabled="!target" @click="move('copy')">Копировать</button
    ><button :disabled="!target || target === wid" @click="move('move')">
      Перенести
    </button>
  </details>
</template>
<style scoped>
.exports {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
a {
  margin: 0;
}
article {
  padding: 10px;
}
button {
  margin: 4px;
}
</style>
