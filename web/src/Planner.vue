<script setup lang="ts">
import { computed, onMounted, ref, nextTick } from "vue";
import History from "./History.vue";
import Board from "./Board.vue";
import BlockConsole from "./BlockConsole.vue";
import Collaboration from "./Collaboration.vue";
import Activity from "./Activity.vue";
const imported = ref<Row>(),
  importMap = ref<Record<string, string | null>>({}),
  searchText = ref(""),
  found = ref<Row[]>([]);
const discussion = ref<InstanceType<typeof Collaboration>>();
type Row = Record<string, any>;
type Api = (path: string, method?: string, body?: unknown) => Promise<any>;
const props = defineProps<{
  workspace: {
    id: string;
    name: string;
    type: string;
    status: string;
    permissions: string[];
  };
  api: Api;
  readonly: boolean;
  initial?: string;
  initialTab?: string;
}>();
const emit = defineEmits(["close"]);
const w = props.workspace,
  api = props.api,
  root = "workspaces/" + w.id;
const has = (key: string) => w.permissions.includes(key);
const can = (key: string) =>
  !props.readonly &&
  w.status === "active" &&
  plan.value?.status !== "archived" &&
  has(key + ":write");
const blocked = ref("");
const plans = ref<Row[]>([]),
  plan = ref<Row>(),
  members = ref<Row[]>([]),
  issues = ref<Row[]>([]),
  health = ref<Row>(),
  budget = ref<Row>();
const busy = ref(false),
  error = ref(""),
  notice = ref(""),
  title = ref(""),
  goal = ref(""),
  newName = ref(""),
  tab = ref("Дерево");
const selected = ref(""),
  draft = ref<Row>({}),
  idea = ref<Row>(),
  risk = ref<Row>(),
  shiftDays = ref(1),
  withIds = ref<string[]>([]);
const conflict = ref<Row>(),
  modal = ref<HTMLDialogElement>(),
  editor = ref<HTMLElement>();
const labels: Row = {
  subgoal: "Подцель",
  task: "Задача",
  activity: "Мероприятие",
  milestone: "Веха",
  not_started: "Не начато",
  in_progress: "В работе",
  blocked: "Заблокировано",
  done: "Завершено",
  initial: "Начальная",
  intermediate: "Промежуточная",
  final: "Конечная",
  low: "Низкая",
  medium: "Средняя",
  high: "Высокая",
  critical: "Критическая",
  open: "Открыт",
  resolved: "Решён",
  name: "Название",
  goal: "Цель",
  status: "Статус",
  reason: "Причина",
  start: "Начало",
  end: "Окончание",
  fact_start: "Факт начала",
  fact_end: "Факт окончания",
  cost_plan: "План, коп.",
  cost_fact: "Факт, коп.",
  cost_type: "Тип затрат",
  recurrence_period: "Период",
  recurrence_count: "Повторения",
  milestone_type: "Тип вехи",
  severity: "Важность",
  assignee_id: "Исполнитель",
  owner_id: "Владелец",
  depends_on: "Предшественники",
  issue_ids: "Риски",
  one_time: "Разовые",
  recurring: "Регулярные",
  week: "Неделя",
  month: "Месяц",
};
const types = ["subgoal", "task", "activity", "milestone"],
  dates = ["start", "end", "fact_start", "fact_end"],
  costs = [
    "cost_plan",
    "cost_fact",
    "cost_type",
    "recurrence_period",
    "recurrence_count",
  ];
const tabs = computed(() => [
  "Дерево",
  "Сроки",
  "Риски",
  "Канбан",
  ...(has("budget:read") ? ["Смета"] : []),
]);
const items = computed<Row[]>(() => plan.value?.items || []);
const get = (id: string) => items.value.find((x) => x.id === id);
const node = computed(() => get(selected.value));
const section = (kind: string) =>
  kind === "subgoal" ? "subgoals" : "structure";
const children = (id?: string) =>
  items.value.filter((x) => x.parent_id === (id || null));
const currentRoot = computed(() => {
  let x = node.value;
  while (x && x.kind !== "subgoal") x = get(x.parent_id);
  return x;
});
const grid = computed(() => {
  const slots = children(currentRoot.value?.id);
  return [0, 1, 2, 3, -1, 4, 5, 6, 7].map((i) => ({
    i,
    x: slots.find((x) => x.slot === i),
  }));
});
const crumbs = computed(() => {
  const list = [];
  let x = node.value;
  while (x) {
    list.unshift(x);
    x = get(x.parent_id);
  }
  return list;
});
const path = () => "plans/" + plan.value!.id;
const target = () => "/items/" + selected.value;
const pct = (n: number) =>
  new Intl.NumberFormat("ru", { maximumFractionDigits: 1 }).format(n) + " %";
const rub = (n: number) =>
  new Intl.NumberFormat("ru", { style: "currency", currency: "RUB" }).format(
    n / 100,
  );
const edges = computed<Row[]>(() => plan.value?.dependencies || []);
const nextItems = computed(() => {
  const set = new Set([selected.value]);
  for (const id of set)
    for (const e of edges.value) if (e.depends_on_id === id) set.add(e.item_id);
  return items.value.filter(
    (x) => set.has(x.id) && x.id !== selected.value && (x.start || x.end),
  );
});
const before = (id: string) =>
  edges.value.filter((e) => e.item_id === id).map((e) => e.depends_on_id);
const covered = (id: string) =>
  plan
    .value!.coverage.filter((r: Row) => r.milestone_id === id)
    .map((r: Row) => r.issue_id);
const dated = computed(() =>
  items.value
    .filter((x) => x.start || x.end)
    .sort((a, b) => (a.start || a.end).localeCompare(b.start || b.end)),
);
const bounds = computed(() => {
  const ds = dated.value
    .flatMap((x) => [x.start, x.end, x.baseline?.start, x.baseline?.end])
    .filter(Boolean)
    .sort();
  return [ds[0], ds[ds.length - 1]];
});
function bar(x: Row) {
  const [a, b] = bounds.value.map(Date.parse),
    unit = 100 / (b - a + 86400000),
    start = Date.parse(x.start || x.end);
  return {
    left: (start - a) * unit + "%",
    width: (Date.parse(x.end || x.start) - start + 86400000) * unit + "%",
  };
}
const late = (id: string) =>
  health.value?.conflicts.some((e: Row) =>
    [e.predecessor, e.successor].includes(id),
  );
function focus(id: string, scroll = true) {
  tab.value = "Дерево";
  selected.value = id;
  idea.value = undefined;
  withIds.value = [];
  const x = get(id);
  draft.value = x
    ? { ...x, depends_on: before(id), issue_ids: covered(id) }
    : {};
  if (scroll && x)
    nextTick(() => editor.value?.scrollIntoView({ block: "start" }));
}
async function all(url: string) {
  const rows = [];
  while (true) {
    const r = await api(url + "?offset=" + rows.length);
    rows.push(...r.items);
    if (!r.items.length || rows.length >= r.total) return rows;
  }
}
let requestGeneration=0;
async function load(id: string) {
  const generation=++requestGeneration;
  const base = "plans/" + id;
  let data;
  try { data = await api(base); } catch (e:any) {
    if (e.status===423) { freeze(id); return; }
    throw e;
  }
  blocked.value="";
  const [h, i, b] = await Promise.all([
    api(base + "/health"),
    all(base + "/issues"),
    has("budget:read") ? api(base + "/budget") : undefined,
  ]);
  if(generation!==requestGeneration)return;
  plan.value = data;
  health.value = h;
  issues.value = i;
  budget.value = b;
  title.value = data.name;
  goal.value = data.goal;
  risk.value = undefined;
  const last = tab.value;
  focus(get(selected.value) ? selected.value : "", false);
  tab.value = last;
}
function freeze(id:string) {
  requestGeneration++;
  blocked.value=id;
  plan.value=undefined; health.value=undefined; budget.value=undefined; issues.value=[];
  selected.value=""; draft.value={}; conflict.value=undefined; found.value=[];
  imported.value=undefined;
}
async function onRevoked(){
  const id=plan.value?.id;
  if(!id)return;
  freeze(id);
  try { await load(id); } catch(e:any) { if(e.status!==423)emit("close"); }
}
async function run(fn: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  notice.value = "";
  try {
    await fn();
  } catch (e: any) {
    if(e.status===423&&plan.value){freeze(plan.value.id);}
    if ([401, 403, 404].includes(e.status)) {
      plan.value = undefined;
      budget.value = undefined;
      issues.value = [];
      plans.value = [];
      conflict.value = undefined;
      draft.value = {};
    }
    error.value = e.message;
  } finally {
    busy.value = false;
  }
}
async function listing() {
  plans.value = await all(root + "/plans");
}
onMounted(() =>
  run(async () => {
    if (has("members:read")) members.value = await all(root + "/members");
    await listing();
    if (props.initial && plans.value.some((x) => x.id === props.initial)) {
      await load(props.initial);
      if(props.initialTab) tab.value=props.initialTab;
    }
  }),
);
async function importFile(e: Event) {
  const input = e.target as HTMLInputElement,
    f = input.files?.[0];
  if (!f) return;
  await run(async () => {
    const doc = JSON.parse(await f.text());
    imported.value = await api("import", "POST", {
      workspace_id: w.id,
      document: doc,
    });
    importMap.value = {};
    await listing();
    await load(imported.value!.plan_id);
  });
  input.value = "";
}
function resolveImport() {
  run(async () => {
    const j = imported.value!;
    const out = await api("import/" + j.id + "/resolve", "POST", {
      version: j.version,
      assignments: importMap.value,
    });
    imported.value = { ...j, ...out };
    importMap.value = {};
    await load(j.plan_id);
  });
}
function open(id: string) {
  run(async () => {
    plan.value = undefined;
    blocked.value = "";
    selected.value = "";
    tab.value = "Дерево";
    await load(id);
  });
}
function create() {
  run(async () => {
    const p = await api(root + "/plans", "POST", { name: newName.value });
    newName.value = "";
    await listing();
    await load(p.id);
  });
}
function write(suffix: string, method: string, body: Row, source?: Row) {
  run(async () => {
    let res;
    try {
      res = await api(path() + suffix, method, body);
    } catch (e: any) {
      if (e.status !== 409 || !e.details?.current || !source) throw e;
      const fields = Object.keys(body).filter(
        (k) => !["version", "milestone_id"].includes(k),
      );
      const direct = !suffix.endsWith("/shift") && method !== "DELETE";
      conflict.value = {
        ...e.details,
        fields: direct ? fields : e.details.conflicts,
        suffix,
        method,
        body,
        source,
        direct,
        choice: {},
      };
      await nextTick();
      modal.value?.showModal();
      return;
    }
    if (suffix === "/items") selected.value = res.id;
    if (suffix === "") await listing();
    await load(plan.value!.id);
    notice.value = "Сохранено";
  });
}
function resolve() {
  const v = conflict.value!;
  const body: Row = { version: v.current.version };
  if (v.body.milestone_id) body.milestone_id = v.body.milestone_id;
  for (const k of v.fields)
    body[k] = v.choice[k] === "mine" ? v.body[k] : v.current[k];
  modal.value?.close();
  conflict.value = undefined;
  if (v.fields.every((k: string) => v.choice[k] === "current"))
    run(() => load(plan.value!.id));
  else write(v.suffix, v.method, body, v.current);
}
function show(k: string, val: any): string {
  if (Array.isArray(val))
    return (
      val
        .map(
          (x) =>
            get(x)?.name || issues.value.find((r) => r.id === x)?.name || x,
        )
        .join(", ") || "—"
    );
  if (k === "owner_id" || k === "assignee_id")
    return members.value.find((x) => x.account_id === val)?.display_name || "—";
  return labels[val] || String(val ?? "—");
}
function add(kind: string, parent?: string, slot?: number) {
  idea.value = {
    kind,
    name: "",
    parent_id: parent,
    slot,
    ...(kind === "milestone" ? { milestone_type: "intermediate" } : {}),
  };
}
function save(keys: string[], suffix = "", method = "PATCH") {
  const x = node.value!,
    body: Row = { version: x.version };
  const source = { ...x, depends_on: before(x.id), issue_ids: covered(x.id) };
  for (const k of keys) body[k] = draft.value[k] === "" ? null : draft.value[k];
  if (suffix === "/coverage") body.milestone_id = x.id;
  write(
    suffix === "/coverage" ? suffix : target() + suffix,
    method,
    body,
    source,
  );
}
function saveRisk() {
  const r = risk.value!,
    body = { name: r.name, severity: r.severity, owner_id: r.owner_id };
  if (r.id)
    write(
      "/issues/" + r.id,
      "PATCH",
      { ...body, status: r.status, version: r.version },
      issues.value.find((i) => i.id === r.id),
    );
  else write("/issues", "POST", body);
}
function remove(x: Row, url: string) {
  if (confirm("Удалить «" + x.name + "» вместе со связями?"))
    write(url, "DELETE", { version: x.version }, x);
}
</script>
<template>
  <div class="planner" :aria-busy="busy">
    <button @click="emit('close')">← Пространства</button>
    <p role="alert" v-if="error">{{ error }}</p>
    <span class="saved" aria-live="polite">{{ notice }}</span>
    <h1>{{ w.name }}</h1>
    <form
      @submit.prevent="
        run(async () => {
          found = (
            await api(root + '/search?q=' + encodeURIComponent(searchText))
          ).items;
        })
      "
    >
      <input
        aria-label="Поиск по пространству"
        v-model.trim="searchText"
        required
      /><button>Найти</button>
    </form>
    <button
      v-for="f in found"
      :key="f.id"
      @click="
        run(async () => {
          await load(f.plan_id);
          focus(f.id);
        })
      "
    >
      {{ f.name }}
    </button>
    <label v-if="can('members')"
      >Импорт JSON v2
      <input type="file" accept=".json,application/json" @change="importFile"
    /></label>
    <div v-if="imported">
      <p>
        Отчёт импорта · назначений для разбора:
        {{ imported.report.pending.length }}
      </p>
      <label v-for="r in imported.report.pending" :key="r.id"
        >{{ r.name || "Нет ФИО" }} · {{ r.reason }}
        <select v-model="importMap[r.id]">
          <option :value="null">Без назначения</option>
          <option
            v-for="m in members.filter((x) => x.ws_role !== 'ws_guest')"
            :value="m.account_id"
            :key="m.account_id"
          >
            {{ m.display_name }}
          </option>
        </select></label
      >
      <button v-if="imported.report.pending.length" @click="resolveImport">
        Применить выбор
      </button>
    </div>
    <a v-if="has('export')" :href="'/api/v1/' + root + '/export'" download
      >Экспорт пространства JSON</a
    >
    <Activity :api="api" :wid="w.id" :labels="labels" :members="members" />
    <form
      v-if="can('members') && (w.type === 'team' || !plans.length)"
      @submit.prevent="create"
    >
      <input
        v-model.trim="newName"
        aria-label="Название плана"
        placeholder="Название плана"
        required
      /><button class="primary" :disabled="busy">Создать план</button>
    </form>
    <nav aria-label="Планы">
      <button
        v-for="p in plans"
        :key="p.id"
        :disabled="busy"
        :aria-pressed="p.id === plan?.id || p.id === blocked"
        @click="open(p.id)"
      >
        {{ p.name || "План заблокирован" }}
      </button>
    </nav>
    <p v-if="!busy && !plans.length && !error">Планов пока нет.</p>
    <BlockConsole v-if="blocked" :key="blocked" :pid="blocked" :api="api" :admin="has('accept')" :manager="has('dilts:completion')" :readonly="props.readonly" @restored="run(async()=>{const id=blocked;await listing();await load(id);tab='Канбан'})"/>
    <template v-if="plan && health">
      <Collaboration
        ref="discussion"
        :key="plan.id"
        :pid="plan.id"
        :api="api"
        :members="members"
        :labels="labels"
        :readonly="props.readonly"
        :writable="
          !props.readonly && plan.status === 'active' && has('comment')
        "
        @revoked="onRevoked"
        @refresh="run(() => load(plan!.id))"
      />
      <History
        :key="plan.id"
        :api="api"
        :plan="plan"
        :write="can('members')"
        :budget="has('budget:read')"
        :exportable="has('export')"
        :wid="w.id"
        @reload="run(() => load(plan!.id))"
        @close="emit('close')"
      />
      <section class="hero">
        <small>ЦЕЛЬ ПЛАНА</small>
        <h2>{{ plan.goal || plan.name }}</h2>
        <button @click="discussion?.discuss('plan', plan.id, plan.name)">
          Обсудить план · {{ discussion?.marker("plan", plan.id) || 0 }}
        </button>
        <button
          @click="discussion?.discuss('plan', plan.id, plan.name, 'goal')"
        >
          Цель · {{ discussion?.marker("plan", plan.id, "goal") || 0 }}</button
        ><br />
        <progress
          max="100"
          :value="plan.progress"
          aria-label="Прогресс плана"
        ></progress>
        {{ pct(plan.progress) }}
        <details v-if="can('goal')">
          <summary>Изменить цель</summary>
          <form
            @submit.prevent="
              write(
                '',
                'PATCH',
                { version: plan.version, name: title, goal },
                plan,
              )
            "
          >
            <input v-model.trim="title" aria-label="План" required /><input
              v-model="goal"
              placeholder="Цель"
              aria-label="Цель"
            /><button>Сохранить цель</button>
          </form>
        </details>
      </section>
      <div class="warnings">
        <button
          v-for="e in health.conflicts"
          :key="e.predecessor + e.successor"
          class="late"
          @click="focus(e.successor)"
        >
          Конфликт сроков · {{ get(e.predecessor)?.name }} →
          {{ get(e.successor)?.name }}
        </button>
        <button
          v-for="id in health.outside"
          :key="id"
          class="warn"
          @click="focus(id)"
        >
          Вне периода · {{ get(id)?.name }}
        </button>
        <button
          v-for="id in health.blocked"
          :key="'b' + id"
          class="late"
          @click="focus(id)"
        >
          Блокировка · {{ get(id)?.name }} — {{ get(id)?.reason }}
        </button>
        <button
          v-if="health.uncovered.length"
          class="warn"
          @click="tab = 'Риски'"
        >
          Риски без вех · {{ health.uncovered.length }}
        </button>
      </div>
      <nav aria-label="Разделы плана">
        <button
          v-for="t in tabs"
          :key="t"
          :aria-pressed="tab === t"
          @click="tab = t"
        >
          {{ t }}
        </button>
      </nav>
      <Board v-if="tab === 'Канбан'" :key="plan.id" :api="api" :plan="plan" :members="members" :readonly="props.readonly||w.status!=='active'" :manager="can('members')" @reload="run(()=>load(plan!.id))" @blocked="freeze" @revoked="emit('close')"/>
      <template v-if="tab === 'Дерево'">
        <nav class="crumbs">
          <button @click="focus('')">Цель</button
          ><button v-for="x in crumbs" :key="x.id" @click="focus(x.id)">
            {{ x.name }}
          </button>
        </nav>
        <div class="matrix">
          <template v-for="{ i, x } in grid" :key="i">
            <button
              v-if="i === -1"
              class="middle"
              @click="focus(currentRoot?.id || '')"
            >
              {{ currentRoot?.name || plan.goal || plan.name }}<br />{{
                pct((currentRoot || plan).progress)
              }}
            </button>
            <button
              v-else-if="x"
              :class="{ chosen: x.id === selected }"
              @click="focus(x.id)"
            >
              <small>{{ i + 1 }} · {{ pct(x.progress) }}</small
              ><br />{{ x.name }}
            </button>
            <button
              v-else
              class="empty"
              :disabled="!can(currentRoot ? 'structure' : 'subgoals')"
              @click="add(currentRoot ? 'task' : 'subgoal', currentRoot?.id, i)"
            >
              ＋ {{ currentRoot ? "Задача" : "Подцель" }} {{ i + 1 }}
            </button>
          </template>
        </div>
        <form
          v-if="idea"
          class="panel"
          @submit.prevent="write('/items', 'POST', idea)"
        >
          <label
            >{{ labels[idea.kind] }}
            <input v-model.trim="idea.name" aria-label="Новый элемент" required
          /></label>
          <select
            v-if="idea.kind === 'milestone'"
            aria-label="Тип новой вехи"
            v-model="idea.milestone_type"
          >
            <option
              v-for="t in ['initial', 'intermediate', 'final']"
              :key="t"
              :value="t"
            >
              {{ labels[t] }}
            </option>
          </select>
          <button class="primary" :disabled="busy">Добавить</button
          ><button type="button" @click="idea = undefined">Отмена</button>
        </form>
        <article v-if="node" ref="editor">
          <small
            >{{ labels[node.kind] }} · {{ pct(node.progress) }} ·
            {{ labels[node.status] }}</small
          >
          <h2>{{ node.name }}</h2>
          <nav aria-label="Обсуждение полей">
            <button @click="discussion?.discuss('item', node.id, node.name)">
              Обсудить элемент · {{ discussion?.marker("item", node.id) || 0 }}
            </button>
            <button
              class="field-marker"
              v-for="field in [
                'name',
                'status',
                'assignee_id',
                ...dates,
                ...(has('budget:read') ? costs : []),
              ]"
              :key="field"
              @click="discussion?.discuss('item', node.id, node.name, field)"
            >
              {{ labels[field] }} ·
              {{ discussion?.marker("item", node.id, field) || 0 }}
            </button>
          </nav>
          <p v-if="node.reason">{{ node.reason }}</p>
          <p v-if="node.assignee_id && has('members:read')">
            {{ show("assignee_id", node.assignee_id) }}
          </p>
          <p v-if="node.start || node.end">
            {{ node.start || "…" }} — {{ node.end || "…" }}
          </p>
          <template v-if="['task', 'activity'].includes(node.kind)">
            <div class="list">
              <button
                v-for="x in children(node.id)"
                :key="x.id"
                @click="focus(x.id)"
              >
                {{ x.name }} · {{ pct(x.progress) }}
              </button>
            </div>
            <button
              v-if="can('structure')"
              class="primary"
              @click="add(types[types.indexOf(node.kind) + 1], node.id)"
            >
              {{
                node.kind === "task" ? "Добавить мероприятие" : "Добавить веху"
              }}
            </button>
          </template>
          <template v-if="can(section(node.kind))">
            <form
              @submit.prevent="
                save(
                  node.kind === 'milestone'
                    ? ['name', 'milestone_type']
                    : ['name'],
                )
              "
            >
              <input
                v-model.trim="draft.name"
                aria-label="Название элемента"
                required
              /><select
                v-if="node.kind === 'milestone'"
                aria-label="Тип вехи"
                v-model="draft.milestone_type"
              >
                <option
                  v-for="t in ['initial', 'intermediate', 'final']"
                  :key="t"
                  :value="t"
                >
                  {{ labels[t] }}
                </option></select
              ><button>Сохранить название</button>
            </form>
            <form v-if="!(plan.kanban_enabled && node.kind==='activity')" @submit.prevent="save(['status', 'reason'], '/status')">
              <select v-model="draft.status" aria-label="Статус">
                <option
                  v-for="s in ['not_started', 'in_progress', 'done', 'blocked']"
                  :key="s"
                  :value="s"
                >
                  {{ labels[s] }}
                </option></select
              ><input
                v-if="draft.status === 'blocked'"
                v-model.trim="draft.reason"
                required
                aria-label="Причина"
                placeholder="Причина"
              /><button>Сохранить статус</button>
            </form>
            <form @submit.prevent="save(['assignee_id'], '/assignee')">
              <select v-model="draft.assignee_id" aria-label="Исполнитель">
                <option :value="null">Без исполнителя</option>
                <option
                  v-for="m in members.filter((x) => x.ws_role !== 'ws_guest')"
                  :key="m.account_id"
                  :value="m.account_id"
                >
                  {{ m.display_name }}
                </option></select
              ><button>Назначить</button>
            </form>
          </template>
          <details v-if="can('gantt')">
            <summary>Даты и зависимости</summary>
            <form @submit.prevent="save(dates)">
              <label v-for="k in dates" :key="k"
                >{{ labels[k] }} <input type="date" v-model="draft[k]" /></label
              ><button>Сохранить даты</button>
            </form>
            <form @submit.prevent="save(['depends_on'], '/deps', 'PUT')">
              <label
                >Предшественники<br /><select
                  multiple
                  v-model="draft.depends_on"
                >
                  <option
                    v-for="x in items.filter((x) => x.id !== selected)"
                    :key="x.id"
                    :value="x.id"
                  >
                    {{ x.name }}
                  </option>
                </select></label
              ><button>Сохранить связи</button>
            </form>
            <form
              @submit.prevent="
                write(
                  target() + '/shift',
                  'POST',
                  {
                    version: node.version,
                    days: shiftDays,
                    followers: Object.fromEntries(
                      withIds.map((id) => [id, get(id)?.version]),
                    ),
                  },
                  node,
                )
              "
            >
              <label
                >Сдвиг в днях
                <input type="number" v-model.number="shiftDays" required
              /></label>
              <label v-for="x in nextItems" :key="x.id"
                ><input type="checkbox" v-model="withIds" :value="x.id" /> Также
                сдвинуть «{{ x.name }}»</label
              ><button>Сдвинуть</button>
            </form>
          </details>
          <details v-if="can('issues') && node.kind === 'milestone'">
            <summary>Покрытие рисков</summary>
            <form @submit.prevent="save(['issue_ids'], '/coverage', 'PUT')">
              <label v-for="i in issues" :key="i.id"
                ><input
                  type="checkbox"
                  :value="i.id"
                  v-model="draft.issue_ids"
                />{{ i.name }}</label
              ><button>Сохранить покрытие</button>
            </form>
          </details>
          <details v-if="can('budget')">
            <summary>Смета элемента</summary>
            <form @submit.prevent="save(costs)">
              <label v-for="k in costs.slice(0, 2)" :key="k"
                >{{ labels[k] }}
                <input
                  type="number"
                  step="1"
                  required
                  v-model.number="draft[k]"
              /></label>
              <select
                aria-label="Тип затрат"
                v-model="draft.cost_type"
                @change="
                  draft.recurrence_period =
                    draft.cost_type === 'recurring' ? 'month' : null;
                  draft.recurrence_count =
                    draft.cost_type === 'recurring' ? 1 : null;
                "
              >
                <option value="one_time">Разовые</option>
                <option value="recurring">Регулярные</option>
              </select>
              <template v-if="draft.cost_type === 'recurring'"
                ><select aria-label="Период" v-model="draft.recurrence_period">
                  <option value="week">Неделя</option>
                  <option value="month">Месяц</option></select
                ><label
                  >Повторения
                  <input
                    v-model.number="draft.recurrence_count"
                    type="number"
                    min="1"
                    required /></label></template
              ><button>Сохранить затраты</button>
            </form>
          </details>
          <button
            v-if="can('members') && !children(selected).length && !(plan.kanban_enabled && node.kind==='activity' && node.kanban_stage!=='planned')"
            @click="remove(node, target())"
          >
            Удалить элемент
          </button>
        </article>
      </template>
      <section v-if="tab === 'Сроки'">
        <h2>График работ</h2>
        <p v-if="!dated.length">Укажите даты у элементов дерева.</p>
        <div v-else class="range">
          <span>{{ bounds[0] }}</span
          ><span>{{ bounds[1] }}</span>
        </div>
        <button
          class="line"
          v-for="x in dated"
          :key="x.id"
          :class="{
            late: late(x.id),
            warn: !late(x.id) && health.outside.includes(x.id),
          }"
          @click="focus(x.id)"
        >
          {{ x.name }} · {{ x.start || "…" }} — {{ x.end || "…" }}
          <span
            v-for="id in before(x.id)"
            :key="id"
            :class="{
              red: health.conflicts.some(
                (e: Row) => e.predecessor === id && e.successor === x.id,
              ),
            }"
          >
            ← {{ get(id)?.name }}</span
          >
          <span class="track"
            ><i
              v-if="x.baseline && (x.baseline.start || x.baseline.end)"
              class="ghost"
              :style="bar({ ...x, ...x.baseline })"
            ></i
            ><i :style="bar(x)"></i></span
          ><small v-if="x.delta_days"
            >Δ начало {{ x.delta_days.start ?? "—" }} / окончание
            {{ x.delta_days.end ?? "—" }} дн.</small
          >
        </button>
      </section>
      <section v-if="tab === 'Риски'">
        <h2>Реестр рисков</h2>
        <button
          v-if="can('issues')"
          @click="risk = { name: '', severity: 'medium', owner_id: null }"
        >
          Добавить риск
        </button>
        <form v-if="risk" @submit.prevent="saveRisk">
          <input
            v-model.trim="risk.name"
            placeholder="Название риска"
            aria-label="Название риска"
            required
          /><select v-model="risk.severity" aria-label="Важность">
            <option
              v-for="s in ['low', 'medium', 'high', 'critical']"
              :key="s"
              :value="s"
            >
              {{ labels[s] }}
            </option>
          </select>
          <select v-model="risk.owner_id" aria-label="Владелец">
            <option :value="null">Без владельца</option>
            <option
              v-for="m in members.filter((x) => x.ws_role !== 'ws_guest')"
              :key="m.account_id"
              :value="m.account_id"
            >
              {{ m.display_name }}
            </option>
          </select>
          <select
            v-if="risk.id"
            v-model="risk.status"
            aria-label="Статус риска"
          >
            <option value="open">Открыт</option>
            <option value="resolved">Решён</option>
          </select>
          <button>Сохранить риск</button>
        </form>
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Вехи</th>
                <th
                  v-for="i in issues"
                  :class="{
                    warn: health.uncovered.includes(i.id),
                    muted: i.status === 'resolved',
                  }"
                  :key="i.id"
                >
                  {{ i.name }}
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="m in items.filter((x) => x.kind === 'milestone')"
                :key="m.id"
              >
                <th>
                  <button @click="focus(m.id)">{{ m.name }}</button>
                </th>
                <td v-for="i in issues" :key="i.id">
                  {{ covered(m.id).includes(i.id) ? "✓" : "—" }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <article
          v-for="i in issues"
          :key="i.id"
          :class="{ muted: i.status === 'resolved' }"
        >
          {{ i.name }} · {{ labels[i.severity] }} · {{ labels[i.status] }}
          {{ show("owner_id", i.owner_id) }}
          <button @click="discussion?.discuss('issue', i.id, i.name)">
            Обсудить риск · {{ discussion?.marker("issue", i.id) || 0 }}
          </button>
          <div v-if="can('issues')">
            <button @click="risk = { ...i }">Изменить</button>
            <button @click="remove(i, '/issues/' + i.id)">Удалить</button>
          </div>
        </article>
      </section>
      <section v-if="tab === 'Смета' && budget && has('budget:read')">
        <h2>Смета</h2>
        <p v-if="budget.baseline !== undefined">
          Baseline {{ rub(budget.baseline) }} · отклонение факт
          {{ rub(budget.delta) }}
        </p>
        <div class="scroll">
          <table>
            <thead>
              <tr>
                <th>Элемент</th>
                <th>План</th>
                <th>Факт</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="x in budget.items" :key="x.id">
                <td>
                  <button @click="focus(x.id)">{{ x.name }}</button>
                </td>
                <td>{{ rub(x.planned) }}</td>
                <td>{{ rub(x.actual) }}</td>
              </tr>
            </tbody>
            <tfoot>
              <tr>
                <th>Итого</th>
                <td>{{ rub(budget.planned) }}</td>
                <td>{{ rub(budget.actual) }}</td>
              </tr>
            </tfoot>
          </table>
        </div>
      </section>
    </template>
    <dialog ref="modal" aria-labelledby="stale">
      <template v-if="conflict"
        ><h2 id="stale">Ваша версия устарела</h2>
        <p>Последнее изменение — {{ conflict.author }}</p>
        <template v-if="conflict.direct">
          <fieldset v-for="k in conflict.fields" :key="k">
            <legend>{{ labels[k] }}</legend>
            <div>Было · {{ show(k, conflict.source[k]) }}</div>
            <label
              ><input
                type="radio"
                :name="k"
                v-model="conflict.choice[k]"
                value="mine"
              />
              Моё · {{ show(k, conflict.body[k]) }}</label
            >
            <label
              ><input
                type="radio"
                :name="k"
                v-model="conflict.choice[k]"
                value="current"
              />
              Текущее · {{ show(k, conflict.current[k]) }}</label
            >
          </fieldset>
          <button
            :disabled="
              !conflict.fields.every((k: string) => conflict!.choice[k])
            "
            @click="resolve"
          >
            Применить выбор
          </button>
        </template>
        <p v-else>Обновите план и повторно проверьте операцию.</p>
        <button
          @click="
            modal?.close();
            run(() => load(plan!.id));
          "
        >
          Загрузить текущую версию
        </button></template
      >
    </dialog>
  </div>
</template>
<style scoped>
.field-marker {
  font-size: 0.85rem;
  padding: 5px 9px;
}
nav,
.list,
.warnings {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0;
}
[aria-pressed="true"],
.middle {
  background: #164e45;
  color: white;
}
.matrix {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.matrix button {
  min-height: 98px;
  padding: 8px;
  overflow-wrap: anywhere;
}
.empty {
  border: 1px dashed #80988e;
  background: #eef3ef;
}
.chosen {
  outline: 3px solid #287968;
}
.crumbs button {
  font-size: 14px;
  border: none;
  background: transparent;
  text-decoration: underline;
}
.saved {
  color: #22624b;
  margin-left: 1em;
}
.hero {
  background: #e5efe9;
}
progress {
  accent-color: #25624f;
  width: 62%;
}
form {
  align-items: end;
}
label {
  max-width: 100%;
}
.warn {
  background: #fff1ca;
  color: #744509;
}
.late,
[role="alert"] {
  background: #ffebe6;
  color: #912c20;
}
.red {
  color: #971e0d;
  font-weight: bold;
}
.muted {
  color: #586860;
  background: #edf0ee;
}
.line {
  width: 100%;
  text-align: left;
  margin: 4px 0;
}
.track {
  display: block;
  position: relative;
  background: #dae6e0;
  height: 10px;
  margin: 7px 0;
}
.track .ghost {
  opacity: 0.35;
  top: -5px;
  height: 7px;
  background: #486b83;
}
.track i {
  position: absolute;
  background: currentColor;
  min-width: 2px;
  height: 100%;
  border-radius: 3px;
}
.range {
  display: flex;
  justify-content: space-between;
  font-size: 14px;
}
.scroll {
  overflow: auto;
  margin-top: 14px;
}
table {
  width: 100%;
  border-collapse: collapse;
}
td,
th {
  padding: 10px;
  text-align: left;
  border-bottom: 1px solid #c9d4ce;
  min-width: 90px;
}
dialog {
  border: 1px solid #cedbd2;
  border-radius: 15px;
  max-width: min(95vw, 600px);
  color: inherit;
}
dialog::backdrop {
  background: #103d3877;
}
fieldset {
  display: grid;
  gap: 5px;
  min-width: 0;
  border: 1px solid #cad8d5;
  margin-bottom: 12px;
  overflow-wrap: anywhere;
}
:disabled {
  cursor: default;
  opacity: 0.75;
}
@media (max-width: 500px) {
  .matrix {
    gap: 5px;
  }
  .matrix button {
    font-size: 14px;
    padding: 4px;
  }
  article,
  section {
    padding: 12px;
  }
}
</style>
