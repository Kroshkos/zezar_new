<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from "vue";
import Ic from "./Icon.vue";
import Planner from "./Planner.vue";
type Row=Record<string,any>;
type Api=(p:string,m?:string,b?:unknown)=>Promise<any>;
const props=defineProps<{api:Api;spaces:Row[];uid:string;orgRole:string;timezone:string;readonly:boolean}>();
const roots=ref<Row[]>([]), rows=ref<Row[]>([]), projects=ref<Record<string,Row>>({}), opened=ref(new Set<string>()), query=ref(""), busy=ref(false), error=ref(""), errors=ref(0);
const active=ref<Row>(), controller=ref<InstanceType<typeof Planner>>();
const visible=computed(()=>{const out:Row[]=[];const seen=new Set<string>();const q=query.value.trim().toLowerCase();
 function visit(n:Row,depth:number){if(seen.has(n.id))return;seen.add(n.id);const p=projects.value[n.id];const descendants=rows.value.filter(r=>r.parent_id===n.id);const group=n.level===2;
 const items:Row[]=p?.plan?.items||[];const tasks=items.filter(i=>i.kind==="task");
 function walkItem(x:Row,d:number){const kids=items.filter(i=>i.parent_id===x.id);out.push({...x,depth:d,project:p,children:kids.length,kind:x.kind});if(opened.value.has(x.id)||q)for(const c of kids)walkItem(c,d+1)}
 out.push({...n,depth,kind:group?"project":"group",children:descendants.length||tasks.length,project:p});
 if(opened.value.has(n.id)||q){if(group){for(const t of tasks)walkItem(t,depth+1)}else for(const d of descendants)visit(d,depth+1)}
 }
 for(const n of roots.value)visit(n,0);
 if(!q)return out;
 const match=new Set<string>();for(let i=out.length-1;i>=0;i--){const x=out[i];if([x.title,x.name,...(x.purchases||[]).map((r:Row)=>r.name)].some(t=>String(t||"").toLowerCase().includes(q))){match.add(x.id);let depth=x.depth;for(let k=i-1;k>=0&&depth>0;k--)if(out[k].depth<depth){match.add(out[k].id);depth=out[k].depth}}}return out.filter(x=>match.has(x.id));
});
const money=(n:number)=>new Intl.NumberFormat("ru-RU",{style:"currency",currency:"RUB"}).format(n/100);
const counts=computed(()=>Object.values(projects.value).reduce((a,p)=>{if(p.plan){a.projects++; for(const i of p.plan.items){if(i.kind==="activity")a.activities++;if(i.kind==="milestone")a.milestones++}}return a},{projects:0,activities:0,milestones:0}));
const totals=computed(()=>{let value=0,eligible=0;for(const p of Object.values(projects.value)){if(p.plan&&p.workspace.permissions.includes("budget:read")){eligible++;for(const i of p.plan.items)if("cost_plan" in i)value+=i.cost_plan*(i.cost_type==="recurring"?i.recurrence_count:1)}}return {value,eligible}});
function totalFor(x:Row){return x.cost_plan*(x.cost_type==="recurring"?x.recurrence_count:1)}
function toggle(id:string){const next=new Set(opened.value);next.has(id)?next.delete(id):next.add(id);opened.value=next}
function expand(){opened.value=new Set([...rows.value.map(r=>r.id),...Object.values(projects.value).flatMap(p=>(p.plan?.items||[]).map((i:Row)=>i.id))])}
async function load(initial=false){if(busy.value)return;busy.value=true;error.value="";errors.value=0;
 try{const anchors=(await props.api("harada/anchors")).items as Row[];const trees=await Promise.all(anchors.map(a=>props.api("harada/tree/"+a.id)));const map=new Map<string,Row>();for(const tree of trees)for(const n of tree.nodes)if(n.level<=2)map.set(n.id,n);
 rows.value=[...map.values()].sort((a,b)=>(a.slot||0)-(b.slot||0));roots.value=rows.value.filter(n=>!map.has(n.parent_id));
 const next:Record<string,Row>={};const nodes=rows.value.filter(n=>n.level===2);
 for(let offset=0;offset<nodes.length;offset+=4)await Promise.all(nodes.slice(offset,offset+4).map(async n=>{try{const link=await props.api("harada/nodes/"+n.id+"/execution");const workspace=await props.api("workspaces/"+link.workspace_id);if(link.blocked){next[n.id]={workspace,link,blocked:true};return}const plan=await props.api("plans/"+link.plan_id);next[n.id]={workspace,link,plan}}catch(e:any){if(e.status===423)next[n.id]={blocked:true};else errors.value++}}));
 projects.value=next;if(initial)opened.value=new Set(rows.value.map(n=>n.id));
 }catch(e:any){rows.value=[];roots.value=[];projects.value={};error.value=e.message||"Не удалось загрузить карту"}finally{busy.value=false}}
function edit(x:Row,kind=""){if(!x.project?.plan&&!x.project?.link)return;active.value={...x.project,item:x.id,kind}}
async function close(){if(controller.value&&!await controller.value.leave())return;active.value=undefined;await load()}
async function leave(){return !controller.value||await controller.value.leave()}
defineExpose({leave,dirty:()=>controller.value?.dirty()||false});
function refresh(){if(!active.value)void load()}
onMounted(()=>{load(true);window.addEventListener("focus",refresh)});
onUnmounted(()=>window.removeEventListener("focus",refresh));
const state:Row={not_started:"Не начато",in_progress:"В работе",done:"Завершено",blocked:"Заблокировано"};
function mayAdd(x:Row){return !props.readonly&&x.project?.workspace.status==="active"&&x.project.workspace.permissions.includes("structure:write")&&(x.kind==="task"||x.kind==="activity"&&(x.project.workspace.permissions.includes("members:write")||x.assignee_id===props.uid))}
</script>
<template>
<section class="portfolio">
 <header class="portfolio-heading"><div><h1>Мероприятия и вехи</h1><p>Все доступные направления и проекты</p></div><button class="portfolio-refresh" :disabled="busy" @click="load()">Обновить</button></header>
 <div class="portfolio-stats" :class="{withbudget:totals.eligible}"><div><small>Проекты</small><strong>{{counts.projects}}</strong></div><div><small>Мероприятия</small><strong>{{counts.activities}}</strong></div><div><small>Вехи</small><strong>{{counts.milestones}}</strong></div><div v-if="totals.eligible"><small>Плановая смета · доступно {{totals.eligible}} проектов</small><strong>{{money(totals.value)}}</strong></div></div>
 <div class="portfolio-tools"><label class="portfolio-search"><Ic n="search"/><input v-model="query" placeholder="Поиск по карте и мероприятиям" aria-label="Поиск по иерархии"/></label><button @click="expand()">Развернуть всё</button><button @click="opened=new Set()">Свернуть всё</button></div>
 <p v-if="error" role="alert">{{error}}</p><p v-if="errors" class="warn">Не удалось обновить часть проектов: {{errors}}. Нажмите «Обновить».</p><p v-if="busy">Загрузка доступных проектов…</p>
 <div class="portfolio-grid" v-if="visible.length"><div class="portfolio-row portfolio-table-head"><span>Структура</span><span>Срок / статус</span><span>Закупки · план</span><span></span></div>
  <div v-for="x in visible" :key="x.id" class="portfolio-row" :class="'portfolio-'+x.kind">
   <div class="portfolio-node" :style="{'--depth':x.depth}"><button class="tree-toggle" v-if="x.children" :aria-expanded="opened.has(x.id)" @click="toggle(x.id)"><Ic :n="opened.has(x.id)?'down':'right'"/></button><span v-else class="tree-spacer"/><span class="portfolio-icon"><Ic v-if="x.kind!=='milestone'" :n="x.kind==='group'?'folder':x.kind==='project'?'grid':x.kind==='task'?'target':'check'"/><span v-else class="diamond"/></span><button v-if="['task','activity','milestone'].includes(x.kind)" class="tree-name" @click="edit(x)">{{x.name}}</button><b v-else>{{x.title}}</b></div>
   <div class="portfolio-date"><small v-if="x.project?.blocked">Заблокирован</small><template v-else><span>{{x.end||'—'}}</span><small v-if="x.status">{{state[x.status]}}</small></template></div>
   <div v-if="'cost_plan' in x" class="portfolio-money"><strong>{{money(totalFor(x))}}</strong><small v-for="(r,i) in (x.purchases||[])" :key="i">{{r.name}} · {{money(r.amount)}}</small></div><span v-else></span>
   <button v-if="mayAdd(x)" class="tree-add" @click="edit(x,x.kind==='task'?'activity':'milestone')">＋ {{x.kind==='task'?'Мероприятие':'Веха'}}</button><button v-else-if="x.project?.blocked&&x.project?.link" class="tree-add" @click="edit(x)">Дилтс</button><span v-else></span>
  </div>
 </div><p v-if="!busy&&!visible.length&&!error">Нет доступных элементов.</p>
 <template v-if="active"><div class="execution-scrim" @click="close"></div><section class="execution-drawer" role="dialog" aria-label="Редактор исполнения" @keydown.esc.stop="close"><div class="drawer-heading"><div><small>{{active.blocked?"План заблокирован":active.workspace.name}}</small><h2>{{active.kind?'Новый элемент':'Карточка элемента'}}</h2></div><button class="drawer-close" aria-label="Закрыть редактор" @click="close"><Ic n="x"/></button></div><Planner ref="controller" :workspace="active.workspace" :api="api" :readonly="readonly" :uid="uid" :org-role="orgRole" :timezone="timezone" :harada-clean="true" :initial="active.link.plan_id" initial-tab="Дерево" :initial-item="active.item" :initial-add="active.kind" :editor-only="true" @close="close"/></section></template>
</section>
</template>
