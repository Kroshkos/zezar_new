<script setup lang="ts">
import { computed, onMounted, ref, nextTick, watch } from "vue";
import Overview from "./Overview.vue";
import PlanViews from "./PlanViews.vue";
import Ic from "./Icon.vue";
import MeterBar from "./Progress.vue";
import {color,initials} from "./ui";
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
  initialCard?: string;
  haradaClean?:boolean;
  initialItem?:string;
  editorOnly?:boolean;
  initialAdd?:string;
  initialRisk?:string;
  uid:string;
  orgRole:string;
  timezone:string;
}>();
const emit = defineEmits(["close","navigated","route","tab"]);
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
  purchases: "Позиции закупок",
  cost_plan: "План, руб.",
  cost_fact: "Факт, руб.",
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
    "purchases",
  ];
const lead=computed(()=>props.readonly||!has("members:read")||props.orgRole==="operator"?"": ["org_admin","org_manager"].includes(props.orgRole)?props.orgRole:has("dilts:completion")?"ws_manager":"")
const icons:Row={"Обзор плана":"chart","Дерево":"tree","Канбан":"board","Задачи и проблемы":"grid","Диаграмма Ганта":"calendar","Риски":"alert","Смета":"wallet","Команда":"users","Мои мероприятия":"check"}
const tabs=computed(()=>Object.keys(icons).filter(t=>t==="Обзор плана"?!!lead.value:t==="Смета"?has("budget:read"):["Команда","Мои мероприятия"].includes(t)?has("members:read"):true))
const cardId=ref(props.initialCard||""),back=ref(""),listMode=ref(false)
const person=(id:string)=>members.value.find(m=>m.account_id===id)?.display_name
const boardRef=ref<InstanceType<typeof Board>>()
const blockRef=ref<InstanceType<typeof BlockConsole>>()
const baseline=ref<Row>({})
const stale=ref<Record<string,Row>>({})
const groups=[["name","milestone_type"],["status","reason"],["assignee_id"],dates,["depends_on"],["issue_ids"],costs]
const clone=(x:Row):Row=>JSON.parse(JSON.stringify(x));
const differs=(a:any,b:any)=>JSON.stringify(a??null)!==JSON.stringify(b??null)
const pending=computed(()=>groups.filter(group=>group.some(k=>differs(draft.value[k],baseline.value[k]))))
const changed=computed(()=>!!node.value&&pending.value.length>0)
const expanded=ref(new Set<string>()), drawerOpen=ref(false)
function toggle(id:string){const next=new Set(expanded.value);next.has(id)?next.delete(id):next.add(id);expanded.value=next}
function closeDrawer(){if(!discard()||(idea.value?.name&&!confirm("Отбросить новый несохранённый элемент?")))return;idea.value=undefined;drawerOpen.value=false;if(props.editorOnly)emit("close")}
function showDrawer(){drawerOpen.value=true;nextTick(()=>editor.value?.querySelector<HTMLElement>("input,button")?.focus())}
function discard(){
 if(!changed.value)return true
 if(!confirm("Отбросить несохранённые правки элемента? Нажмите «Отмена», чтобы остаться в редакторе."))return false
 draft.value=clone(baseline.value);stale.value={}
 return true
}
function allowChange(){return (!boardRef.value||boardRef.value.leave())&&discard()}
async function leave(){
 if(blockRef.value)return await blockRef.value.leave()
 return allowChange()
}
defineExpose({leave,navigate,dirty:()=>!!(changed.value||blockRef.value?.dirty()||boardRef.value?.dirty)})
watch([()=>plan.value?.id,blocked,tab],()=>{
 if(!props.editorOnly&&(plan.value||blocked.value))emit("route",plan.value?.id||blocked.value,plan.value?tab.value:"")
})
watch(tab,()=>{notice.value="";emit("tab",tab.value);if(tab.value!=="Дерево")drawerOpen.value=false})
function navigate(t:string,id=""){
 if(tab.value!==t&&!allowChange())return false
 cardId.value=id;back.value="";tab.value=t;emit("navigated");window.scrollTo(0,0);return true
}
function openIssue(i:Row){
 if(!navigate("Риски"))return
 risk.value=can("issues")?{...i}:undefined
 nextTick(()=>document.getElementById(can("issues")?"risk-form":"issue-"+i.id)?.scrollIntoView({block:"center"}))
}
function toggleCoverage(m:Row,id:string){
 const ids:string[]=covered(m.id)
 write("/coverage","PUT",{milestone_id:m.id,version:m.version,issue_ids:ids.includes(id)?ids.filter(k=>k!==id):[...ids,id]}, {...m,issue_ids:ids})
}
async function leavePlan(){
 if(busy.value||!await leave())return
 emit("route","","")
 draft.value={};baseline.value={};stale.value={}
 
 run(async()=>{requestGeneration++;blocked.value="";plan.value=undefined;health.value=undefined;issues.value=[];budget.value=undefined;selected.value="";title.value="";goal.value="";tab.value="Дерево";back.value="";cardId.value="";await listing()})
}
const items = computed<Row[]>(() => plan.value?.items || []);
const get = (id: string) => items.value.find((x) => x.id === id);
const node = computed(() => get(selected.value));
function canItem(key:string){if(!can(key))return false;if(!props.haradaClean||has("members:write"))return true;const n=node.value;return !!n&&(n.kind==="activity"?n.assignee_id===props.uid:n.kind==="milestone"?get(n.parent_id)?.assignee_id===props.uid:false)}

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
function focus(id: string, scroll = true, internal=false) {
  if(!internal&&!allowChange())return
  if(!internal)notice.value=""
  if(tab.value!=="Дерево"&&scroll&&plan.value)back.value=tab.value;
  tab.value = "Дерево";
  selected.value = id;
  idea.value = undefined;
  withIds.value = [];
  const x = get(id);
  draft.value = x
    ? { ...clone(x), depends_on: before(id), issue_ids: covered(id) }
    : {};
  baseline.value=clone(draft.value);stale.value={}
  if(props.haradaClean&&x&&(scroll||props.editorOnly))showDrawer();
  else if (scroll && x) nextTick(() => editor.value?.scrollIntoView({ block: "start" }));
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
async function load(id: string, savedKeys:string[]=[]) {
  const generation=++requestGeneration;
  const base = "plans/" + id;
  try { const data=await api(base);
  const [h, i, b] = await Promise.all([
    api(base + "/health"),
    all(base + "/issues"),
    has("budget:read") ? api(base + "/budget") : undefined,
  ]);
  if(generation!==requestGeneration)return;
  // Keep untouched form groups independent, including their original conflict versions.
  const prior=baseline.value, edits=draft.value, originals=stale.value
  const keep=pending.value.filter(keys=>!keys.some(k=>savedKeys.includes(k)))
  blocked.value="";plan.value = data;
  health.value = h;
  issues.value = i;
  budget.value = b;
  title.value = data.name;
  goal.value = data.goal;
  risk.value = undefined;
  const last = tab.value;
  focus(get(selected.value) ? selected.value : "", false,true);
  if(node.value&&prior.id===selected.value){
    for(const keys of keep){
      if(keys===costs&&!has("budget:read"))continue
      const original=originals[keys[0]]||prior
      if(keys.some(k=>differs(original[k],baseline.value[k])))stale.value[keys[0]]=original
      for(const k of keys)draft.value[k]=edits[k]
    }
  }
  tab.value = last;
  }catch(e:any){
   if(generation!==requestGeneration)return;
   if(e.status===423){freeze(id);return}
   throw e
  }
}
function freeze(id:string) {
  requestGeneration++;
  blocked.value=id; modal.value?.close();cardId.value="";back.value="";risk.value=undefined;idea.value=undefined;
  plan.value=undefined; health.value=undefined; budget.value=undefined; issues.value=[];
  selected.value=""; draft.value={};baseline.value={};stale.value={};notice.value=""; conflict.value=undefined; found.value=[];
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
      requestGeneration++; modal.value?.close(); found.value=[]; imported.value=undefined;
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
      if(props.initialTab&&tabs.value.includes(props.initialTab)) tab.value=props.initialTab;
      else if(lead.value)tab.value="Обзор плана";
      await load(props.initial);
      if(props.initialRisk&&plan.value){const r=issues.value.find(i=>i.id===props.initialRisk);if(r)openIssue(r);else if(props.initialRisk==="new"&&can("issues"))risk.value={name:"",severity:"medium",owner_id:null};}
      if(props.haradaClean&&props.initialItem&&get(props.initialItem)){focus(props.initialItem,false);tab.value="Дерево";showDrawer();if(props.initialAdd)add(props.initialAdd,props.initialItem)}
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
    navigate("Дерево");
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
    navigate(lead.value?"Обзор плана":"Дерево");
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
    if (suffix === "/items") {selected.value = res.id;idea.value=undefined;if(props.haradaClean)showDrawer()}
    const same=source?.id===selected.value&&!!selected.value
    const keys=same?Object.keys(body):[]
    if (suffix === "") await listing();
    await load(plan.value!.id,keys);
    if(plan.value)notice.value = suffix==="/coverage"?"Связи вехи сохранены":keys.includes("status")?"Статус сохранён":keys.includes("name")?"Название сохранено":keys.includes("assignee_id")?"Исполнитель сохранён":keys.includes("start")?"Даты сохранены":"Сохранено";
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
    run(() => load(plan.value!.id,v.fields));
  else write(v.suffix, v.method, body, v.current);
}
function show(k: string, val: any): string {
  if(k==="purchases"&&Array.isArray(val))return val.map(r=>r.name+" — "+rub(r.amount)).join("; ")||"—";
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
  if(!discard())return
  nextTick(()=>document.querySelector<HTMLInputElement>('[aria-label="Новый элемент"]')?.focus());
  if(props.haradaClean)showDrawer();
  idea.value = {
    kind,
    name: "",
    parent_id: parent,
    slot,
    ...(kind === "milestone" ? { milestone_type: "intermediate" } : {}),
  };
}
const purchaseMode=computed(()=>Array.isArray(draft.value.purchases));
const purchaseTotal=computed(()=>purchaseMode.value?draft.value.purchases.reduce((n:number,r:Row)=>n+r.amount,0):draft.value.cost_plan||0);
function kopecks(text:string){const [a,b=""]=text.trim().replace(",",".").split(".");return Number(a)*100+Number((b+"00").slice(0,2))*(a.startsWith("-")?-1:1)}
function changeMoney(e:Event,k:string,index=-1){const el=e.target as HTMLInputElement;if(!el.checkValidity())return;const n=kopecks(el.value);if(!Number.isSafeInteger(n))return;if(index>=0)draft.value.purchases[index].amount=n;else draft.value[k]=n;}
function addPurchase(){if(!purchaseMode.value){draft.value.purchases=[{name:"",amount:Math.max(0,draft.value.cost_plan||0)}]}else draft.value.purchases.push({name:"",amount:0})}
function save(keys: string[], suffix = "", method = "PATCH") {
  const source=stale.value[keys[0]]||baseline.value
  const x=node.value!,body:Row={version:source.version}
  for (const k of keys) {
    if(k==="purchases"&&!purchaseMode.value)continue;
    body[k] = draft.value[k] === "" ? null : draft.value[k];
  }
  if(keys.includes("purchases")&&purchaseMode.value)body.cost_plan=purchaseTotal.value;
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
  <div class="planner" :class="{'editor-only':props.editorOnly}" :aria-busy="busy">
    <div v-if="(plan||blocked)&&!props.editorOnly" class="between wrap plan-title"><button class="link" @click="leavePlan" :disabled="busy">← Все планы</button><small v-if="plan">{{plan.status==='archived'?'Архив':'План'}} · {{plan.name}}</small></div>
    <button v-else-if="!props.editorOnly" @click="emit('close')" class="mobile">← Пространства</button>
    <p role="alert" v-if="error">{{ error }}</p>
    <span class="saved" aria-live="polite">{{ notice }}</span>
    <section v-if="!plan&&!blocked" class="plan-index"><h1>{{ w.name }}</h1>
    <div class="between wrap"><h2>Планы</h2><small>{{plans.length}} · {{w.type==='team'?'Команда':w.type==='project'?'Проект':'Песочница'}}</small></div>
    <form
      v-if="!props.haradaClean&&can('members') && (w.type === 'team' || !plans.length)"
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
        class="box listing" :aria-label="p.name || 'План заблокирован'"
        @click="open(p.id)"
      >
        {{ p.name || "План заблокирован" }}
      </button>
    </nav>
    <p v-if="!busy && !plans.length && !error">Планов пока нет. {{can("members")?"Введите название первого плана. Затем добавьте подцели в дерево.":""}}</p>
    <details class="extras"><summary>Поиск, лента и файлы</summary>    <form
      @submit.prevent="
        run(async () => {
          found = (
            await api(root + '/search?q=' + encodeURIComponent(searchText))
          ).items;
        })
      "
    >
      <input
        aria-label="Поиск по пространству" placeholder="Найти элемент плана"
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
    <label v-if="!props.haradaClean&&can('members')" class="import-file">Импорт JSON v2
      <input type="file" accept=".json,application/json" @change="importFile"/>
    </label>
    <a v-if="has('export')" :href="'/api/v1/' + root + '/export'" download
      >Экспорт пространства JSON</a
    >
    <Activity :api="api" :wid="w.id" :labels="labels" :members="members" />
    </details>
    </section><BlockConsole ref="blockRef" v-if="blocked" :key="blocked" :pid="blocked" :api="api" :admin="has('accept')" :manager="has('dilts:completion')" :readonly="props.readonly" @restored="run(async()=>{const id=blocked;await listing();await load(id);tab='Канбан'})"/>
    <template v-if="plan && health">
    <div class="box" v-if="imported && imported.plan_id===plan.id">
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
      <section v-if="!props.editorOnly" class="plan-head">
        
        <h1>{{ plan.goal || plan.name }}</h1>
        <button @click="discussion?.discuss('plan', plan.id, plan.name)">
          Обсудить план · {{ discussion?.marker("plan", plan.id) || 0 }}
        </button>
        <button
          @click="discussion?.discuss('plan', plan.id, plan.name, 'goal')"
        >
          Цель · {{ discussion?.marker("plan", plan.id, "goal") || 0 }}</button
        >
        <details v-if="!props.haradaClean&&can('goal')">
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
      <div v-if="!props.editorOnly" class="warnings">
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
          @click="navigate('Риски')"
        >
          Риски без вех · {{ health.uncovered.length }}
        </button>
      </div>
      <Teleport to="#projectnav" v-if="!props.haradaClean">
      <nav aria-label="Разделы плана"><div class="group">Текущий план</div>
      <button v-for="t in tabs" :key="t" class="sidebtn" :class="{active:tab===t}" :aria-pressed="tab===t" @click="navigate(t)"><Ic :n="icons[t]"/>{{t==="Дерево"?(props.haradaClean?"Мероприятия и вехи":"Дерево целей"):t}}</button>
      </nav></Teleport>
      <Overview v-if="tab==='Обзор плана'&&lead" :plan="plan" :issues="issues" :members="members" :health="health" :role="lead" :timezone="timezone" @refresh="run(()=>load(plan!.id))" @item="focus" @risk="openIssue" @card="navigate('Канбан',$event)" @board="navigate('Канбан')"/>
      <PlanViews v-if="tab==='Задачи и проблемы'||tab==='Диаграмма Ганта'" :tab="tab" :plan="plan" :issues="issues" :health="health" :uid="uid" :editable="can('issues')" :create="can('structure')" :busy="busy" @item="focus" @risk="openIssue" @risks="navigate('Риски')" @coverage="toggleCoverage" @add="(id:string)=>{back=tab;focus(id,false);add('milestone',id)}"/>
      <section class="box" v-if="tab==='Команда' && has('members:read')"><h2>Команда пространства</h2>
      <details v-for="m in members" :key="m.account_id"><summary>{{initials(m.display_name)}} · {{m.display_name}} · {{items.filter(x=>x.assignee_id===m.account_id).length}}</summary>
      <button class="listing" v-for="x in items.filter(x=>x.assignee_id===m.account_id)" :key="x.id" @click="focus(x.id)">{{labels[x.kind]}} · {{x.name}}</button></details></section>
      <section class="list" v-if="tab==='Мои мероприятия'&&has('members:read')"><h2>Мои мероприятия</h2>
      <p class="muted" v-if="!items.some(x=>x.kind==='activity'&&x.assignee_id===uid)">Назначений пока нет.</p>
      <button class="box listing" v-for="x in items.filter(x=>x.kind==='activity'&&x.assignee_id===uid)" :key="x.id" @click="plan!.kanban_enabled?navigate('Канбан',x.id):focus(x.id)">{{x.name}} · {{labels[x.status]}} · {{x.end||'Без срока'}}</button></section>
      <Board ref="boardRef" :initial-card="cardId" v-if="tab === 'Канбан'" :key="plan.id" :api="api" :plan="plan" :members="members" :readonly="props.readonly||w.status!=='active'" :manager="can('members')" @reload="run(()=>load(plan!.id))" @blocked="freeze" @revoked="emit('close')"/>
      <template v-if="tab === 'Дерево'">
        <div v-if="!props.haradaClean" class="between wrap tree-tools"><nav class="crumbs">
          <button v-if="back" class="link" @click="navigate(back)">← {{back}}</button>
          <button @click="focus('')">Цель</button
          ><button v-for="x in crumbs" :key="x.id" @click="focus(x.id)">
            {{ x.name }}
          </button>
        </nav><button class="link" @click="listMode=!listMode"><Ic :n="listMode?'grid':'list'"/>{{listMode?'Матрица':'Список'}}</button></div>
        <div v-if="props.haradaClean&&!props.editorOnly" class="execution-tree">
          <div class="tree-heading"><h2>Задачи проекта</h2><button @click="expanded=new Set(items.map(i=>i.id))">Развернуть всё</button><button @click="expanded=new Set()">Свернуть всё</button></div>
          <article class="execution-branch" v-for="t in items.filter(x=>x.kind==='task')" :key="t.id">
            <div class="execution-row task"><button class="tree-toggle" :aria-expanded="expanded.has(t.id)" @click="toggle(t.id)"><Ic :n="expanded.has(t.id)?'down':'right'"/></button><button class="tree-name" @click="focus(t.id)"><Ic n="target"/>{{t.name}}</button><span class="tree-count">{{children(t.id).length}} мер.</span><button v-if="can('structure')" class="tree-add" @click="focus(t.id,false);add('activity',t.id)">＋ Мероприятие</button></div>
            <template v-if="expanded.has(t.id)"><div v-for="a in children(t.id)" :key="a.id">
              <div class="execution-row activity"><button class="tree-toggle" :aria-expanded="expanded.has(a.id)" @click="toggle(a.id)"><Ic :n="expanded.has(a.id)?'down':'right'"/></button><button class="tree-name" @click="focus(a.id)"><Ic n="check"/>{{a.name}}</button><span class="tree-count">{{a.end||'Без срока'}}</span><button v-if="can('structure')" class="tree-add" @click="focus(a.id,false);add('milestone',a.id)">＋ Веха</button></div>
              <div v-if="expanded.has(a.id)" v-for="m in children(a.id)" :key="m.id" class="execution-row milestone"><button class="tree-name" @click="focus(m.id)"><span class="diamond"/>{{m.name}}</button><span class="tree-count">{{m.end||'Без срока'}}</span></div>
            </div></template>
          </article>
        </div>
        <div v-else-if="!props.haradaClean" :class="listMode?'list':'matrix'">
          <template v-for="{i,x} in grid" :key="i">
          <button v-if="i===-1" :class="listMode?'listing box':'tile center'" @click="focus(currentRoot?.id||'')">
          <span class="row"><span class="symbol"><Ic n="target"/></span><b>{{currentRoot?'Подцель':'Главная цель'}}</b></span>
          <span class="name">{{currentRoot?.name||plan.goal||plan.name}}</span>
          <MeterBar :value="(currentRoot||plan).progress"/></button>
          <button v-else-if="x" :class="[listMode?'listing box':'tile',{chosen:x.id===selected}]" :style="color(i)" @click="focus(x.id,!!currentRoot)">
          <span class="between"><span class="symbol"><Ic :n="['rocket','book','monitor','meg','camera','chart','cap','target'][i]"/></span><span class="avatar" v-if="person(x.assignee_id)">{{initials(person(x.assignee_id)!)}}</span></span>
          <span class="col grow"><small>{{labels[x.kind]}} {{i+1}}</small><span class="name">{{x.name}}</span></span><MeterBar :value="x.progress"/>
          </button>
          <button v-else-if="!listMode||can(currentRoot?'structure':'subgoals')" :class="listMode?'listing box':'tile empty'" :disabled="!can(currentRoot?'structure':'subgoals')" @click="add(currentRoot?'task':'subgoal',currentRoot?.id,i)">＋ {{currentRoot?'Задача':'Подцель'}} {{i+1}}</button>
          </template>
        </div>
        <div v-if="props.haradaClean&&drawerOpen&&!props.editorOnly" class="execution-scrim" @click="closeDrawer"></div>
        <div :class="props.haradaClean&&!props.editorOnly?'execution-drawer':''" v-if="!props.haradaClean||drawerOpen||props.editorOnly" @keydown.esc.stop="props.haradaClean&&closeDrawer()">
        <div v-if="props.haradaClean&&!props.editorOnly" class="drawer-heading"><div><small>Редактор исполнения</small><h2>{{idea?'Новый элемент':node?.name||'Карточка'}}</h2></div><button class="drawer-close" aria-label="Закрыть редактор" @click="closeDrawer"><Ic n="x"/></button></div>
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
        <article :inert="busy" class="box editor" v-if="node&&(!props.haradaClean||!idea)" ref="editor"><button class="link" v-if="back" @click="navigate(back)">← Вернуться</button>
          <small
            >{{ labels[node.kind] }} · {{ pct(node.progress) }} ·
            {{ labels[node.status] }}</small
          >
          <h2>{{ node.name }}</h2>
            <button @click="discussion?.discuss('item', node.id, node.name)">
              Обсудить элемент · {{ discussion?.marker("item", node.id) || 0 }}
            </button>
          <p class="unsaved" v-if="changed" role="status">Не сохранено · {{pending.map(g=>labels[g[0]]).join(", ")}}</p>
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
              v-if="can('structure')&&(node.kind==='task'||canItem('structure'))"
              class="primary"
              @click="add(types[types.indexOf(node.kind) + 1], node.id)"
            >
              {{
                node.kind === "task" ? "Добавить мероприятие" : "Добавить веху"
              }}
            </button>
          </template>
          <template v-if="canItem(section(node.kind))">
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
          <details :open="props.haradaClean" v-if="canItem('gantt')">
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
          <details v-if="canItem('issues') && node.kind === 'milestone'">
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
          <details open v-if="props.haradaClean&&has('budget:read')&&node.kind!=='activity'"><summary>Накопительная смета</summary><p>План: {{rub(node.budget_planned||0)}} · Факт: {{rub(node.budget_actual||0)}}</p><small>Смета рассчитывается из мероприятий. Вехи не имеют собственной сметы.</small></details>
          <details :open="props.haradaClean" v-if="has('budget:read')&&(!props.haradaClean||node.kind==='activity')">
            <summary>Смета элемента</summary>
            <div v-if="!canItem('budget')"><p v-for="(r,i) in (node.purchases||[])" :key="i">{{r.name}} — {{rub(r.amount)}}</p><p>План: {{rub(node.cost_plan)}} · Факт: {{rub(node.cost_fact)}}</p></div>
            <form v-else @submit.prevent="save(costs)">
              <template v-if="props.haradaClean">
                <div v-for="(r,i) in (draft.purchases||[])" :key="i" class="purchase-line"><label>Что покупаем<input v-model.trim="r.name" required maxlength="500" placeholder="Наименование закупки"/></label><label>Стоимость, ₽<input type="number" min="0" max="90071992547409" step="0.01" required :value="r.amount/100" @change="changeMoney($event,'purchases',Number(i))"/></label><button type="button" aria-label="Удалить закупку" @click="draft.purchases.splice(i,1)">×</button></div>
                <button type="button" class="tree-add" @click="addPurchase">＋ Добавить закупку</button>
                <label v-if="!purchaseMode&&draft.cost_plan">Ранее внесённая сумма, ₽<input type="number" step="0.01" :value="draft.cost_plan/100" readonly/></label>
                <div class="purchase-total">Итого план: {{rub(purchaseTotal)}}</div>
                <label>Факт, ₽<input type="number" step="0.01" required :value="(draft.cost_fact||0)/100" @change="changeMoney($event,'cost_fact')"/></label>
              </template>
              <label v-else v-for="k in costs.slice(0,2)" :key="k">{{k==='cost_plan'?'План, коп.':'Факт, коп.'}}<input type="number" step="1" required v-model.number="draft[k]"/></label>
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
          <details class="field-discussions"><summary>Обсуждения полей</summary><nav aria-label="Обсуждение полей">
            <button
              class="field-marker"
              v-for="field in [
                'name',
                'status',
                'assignee_id',
                ...dates,
                ...(has('budget:read')&&(!props.haradaClean||node.kind==='activity') ? costs : []),
              ]"
              :key="field"
              @click="discussion?.discuss('item', node.id, node.name, field)"
            >
              {{ labels[field] }} ·
              {{ discussion?.marker("item", node.id, field) || 0 }}
            </button>
          </nav></details>
          <button
            v-if="(!props.haradaClean||!node||!['subgoal','task'].includes(node.kind))&&can('members') && !children(selected).length && !(plan.kanban_enabled && node.kind==='activity' && node.kanban_stage!=='planned')"
            @click="remove(node, target())"
          >
            Удалить элемент
          </button>
        </article>
        </div>
      </template>
      <section v-if="tab === 'Риски'">
        <h2>Реестр рисков</h2>
        <button
          v-if="can('issues')"
          @click="risk = { name: '', severity: 'medium', owner_id: null }"
        >
          Добавить риск
        </button>
        <form id="risk-form" v-if="risk" @submit.prevent="saveRisk">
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
        <article
          v-for="i in issues" class="box" :id="'issue-'+i.id"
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
        <p v-if="budget.legacy?.length" class="warn">Старые суммы вне мероприятий исключены из итогов. <span v-for="x in budget.legacy" :key="x.id">{{x.name}}: {{rub(x.planned)}} (факт {{rub(x.actual)}}); </span></p>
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
                  <button @click="focus(x.id)">{{ x.name }}</button><small v-for="(r,i) in (x.purchases||[])" :key="i" style="display:block">{{r.name}} · {{rub(r.amount)}}</small>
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
      <History v-if="!props.editorOnly"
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
            run(() => load(plan!.id,conflict?.fields||[]));
          "
        >
          Загрузить текущую версию
        </button></template
      >
    </dialog>
  </div>
</template>
