<script setup lang="ts">
import {computed,onMounted,onUnmounted,ref} from "vue";
import Ic from "./Icon.vue";
import Planner from "./Planner.vue";
import PlanViews from "./PlanViews.vue";
import {color,stages} from "./ui";
import {within as scopeWithin,itemsForTask,issuesForTask,membersForTask} from "./portfolioScope";
type Row=Record<string,any>;
type Api=(p:string,m?:string,b?:unknown)=>Promise<any>;
const props=defineProps<{api:Api;spaces:Row[];uid:string;orgRole:string;timezone:string;readonly:boolean;tab:string}>();
const emit=defineEmits(["section"]);
const roots=ref<Row[]>([]), rows=ref<Row[]>([]), projects=ref<Record<string,Row>>({}), opened=ref(new Set<string>()), query=ref(""), busy=ref(false), error=ref(""), errors=ref(0);
const filters=ref<string[]>(["","","",""]);
const active=ref<Row>(), controller=ref<InstanceType<typeof Planner>>();
const treeTab=computed(()=>props.tab==="Дерево"||props.tab==="Смета");
const title=computed(()=>props.tab==="Дерево"?"Мероприятия и вехи":props.tab);
const levels=["Цель","Направление","Проект","Задача"];
const state:Row={not_started:"Не начато",in_progress:"В работе",done:"Завершено",blocked:"Заблокировано",open:"Открыт",resolved:"Решён"};
const stageNames:Row={planned:"Запланировано",initiation:"Инициация",implementation:"Реализация",reporting:"Отчётность",acceptance:"Приёмка",done:"Завершено"};
const severityNames:Row={low:"Низкая",medium:"Средняя",high:"Высокая",critical:"Критическая"};
const allNodes=computed(()=>{const nodes=new Map<string,Row>();for(const r of rows.value)nodes.set(r.id,r);for(const p of Object.values(projects.value))for(const i of p.plan?.items||[])if(i.kind==="task")nodes.set(i.id,{...i,title:i.name,level:3,parent_id:p.node.id});return nodes});
function within(id:string,ancestor:string){return scopeWithin(allNodes.value,id,ancestor)}
function options(level:number){const parents=filters.value.slice(0,level).filter(Boolean);return [...allNodes.value.values()].filter(x=>x.level===level&&parents.every(p=>within(x.id,p))).sort((a,b)=>a.title.localeCompare(b.title,"ru"))}
function setFilter(level:number,value:string){const next=filters.value.slice();next[level]=value;for(let i=level+1;i<4;i++)next[i]="";filters.value=next;if(value){const expand=new Set(opened.value);let n=allNodes.value.get(value);while(n){expand.add(n.id);n=allNodes.value.get(n.parent_id)}opened.value=expand}}
const selection=computed(()=>filters.value.filter(Boolean).at(-1)||"");
const taskFilter=computed(()=>filters.value[3]);
const projectFilter=computed(()=>taskFilter.value?allNodes.value.get(taskFilter.value)?.parent_id||"":selection.value);
const selectedProjects=computed(()=>Object.values(projects.value).filter(p=>within(p.node.id,projectFilter.value)));
function includedItems(p:Row):Row[]{return itemsForTask(p.plan?.items||[],taskFilter.value)}
function permittedBudget(p:Row){return !!p.plan&&p.workspace?.permissions.includes("budget:read")}
const money=(n:number)=>new Intl.NumberFormat("ru-RU",{style:"currency",currency:"RUB"}).format(n/100);
function sumProject(p:Row){if(!permittedBudget(p))return null;const x=taskFilter.value?includedItems(p).find(i=>i.id===taskFilter.value):p.plan;return x?{planned:x.budget_planned||0,actual:x.budget_actual||0}:null}
const totals=computed(()=>{let value=0,actual=0,eligible=0;for(const p of selectedProjects.value){const s=sumProject(p);if(s){eligible++;value+=s.planned;actual+=s.actual}}return {value,actual,eligible}});
function branchBudget(n:Row){let planned=0,actual=0,count=0;for(const p of selectedProjects.value)if(within(p.node.id,n.id)){const sums=sumProject(p);if(sums){planned+=sums.planned;actual+=sums.actual;count++}}return count?{planned,actual,count}:null}
const counts=computed(()=>selectedProjects.value.reduce((a,p)=>{if(p.plan){a.projects++;for(const i of includedItems(p)){if(i.kind==="activity")a.activities++;if(i.kind==="milestone")a.milestones++}}return a},{projects:0,activities:0,milestones:0}));
const visible=computed(()=>{const out:Row[]=[];const seen=new Set<string>();const q=query.value.trim().toLowerCase();const selectedIds=new Set(selectedProjects.value.map(p=>p.node.id));
 function visit(n:Row,depth:number){if(seen.has(n.id))return;seen.add(n.id);const p=projects.value[n.id];const group=n.level===2;
 if(group&&!selectedIds.has(n.id))return;
 if(!group&&projectFilter.value&&!within(n.id,projectFilter.value)&&!within(projectFilter.value,n.id))return;
 if(props.tab==="Смета"&&group&&!permittedBudget(p||{}))return;
 if(props.tab==="Смета"&&!group&&!branchBudget(n))return;
 const descendants=rows.value.filter(r=>r.parent_id===n.id);
 const items=includedItems(p||{});const tasks=items.filter(i=>i.kind==="task");
 function walkItem(x:Row,d:number){if(props.tab==="Смета"&&x.kind==="milestone")return;const kids=items.filter(i=>i.parent_id===x.id&&(props.tab!=="Смета"||i.kind!=="milestone"));out.push({...x,depth:d,project:p,children:kids.length,kind:x.kind});if(opened.value.has(x.id)||q)for(const c of kids)walkItem(c,d+1)}
 out.push({...n,depth,kind:group?"project":"group",children:descendants.length||tasks.length,project:p,budget:branchBudget(n)});
 if(opened.value.has(n.id)||q){if(group){for(const t of tasks)walkItem(t,depth+1)}else for(const d of descendants)visit(d,depth+1)}
 }
 for(const n of roots.value)visit(n,0);
 if(!q)return out;
 const match=new Set<string>();for(let i=out.length-1;i>=0;i--){const x=out[i];if([x.title,x.name,...(x.purchases||[]).map((r:Row)=>r.name)].some(t=>String(t||"").toLowerCase().includes(q))){match.add(x.id);let depth=x.depth;for(let k=i-1;k>=0&&depth>0;k--)if(out[k].depth<depth){match.add(out[k].id);depth=out[k].depth}}}return out.filter(x=>match.has(x.id));
});
function toggle(id:string){const next=new Set(opened.value);next.has(id)?next.delete(id):next.add(id);opened.value=next}
function expand(){opened.value=new Set([...rows.value.map(r=>r.id),...Object.values(projects.value).flatMap(p=>(p.plan?.items||[]).map((i:Row)=>i.id))])}
async function all(path:string){let out:Row[]=[];while(true){const page=await props.api(path+"?offset="+out.length);out.push(...page.items);if(!page.items.length||out.length>=page.total)return out}}
async function load(initial=false){if(busy.value)return;busy.value=true;error.value="";errors.value=0;
 try{const anchors=(await props.api("harada/anchors")).items as Row[];const trees=await Promise.all(anchors.map(a=>props.api("harada/tree/"+a.id)));const map=new Map<string,Row>();for(const tree of trees)for(const n of tree.nodes)if(n.level<=2)map.set(n.id,n);
 rows.value=[...map.values()].sort((a,b)=>(a.slot||0)-(b.slot||0));roots.value=rows.value.filter(n=>!map.has(n.parent_id));
 const next:Record<string,Row>={};const nodes=rows.value.filter(n=>n.level===2);
 for(let offset=0;offset<nodes.length;offset+=4)await Promise.all(nodes.slice(offset,offset+4).map(async n=>{try{const link=await props.api("harada/nodes/"+n.id+"/execution");const workspace=await props.api("workspaces/"+link.workspace_id);if(link.blocked){next[n.id]={node:n,workspace,link,blocked:true};return}const plan=await props.api("plans/"+link.plan_id);const p:Row={node:n,workspace,link,plan};
 const base="plans/"+link.plan_id;const tasks:Promise<any>[]=[];
 if(["Риски","Задачи и проблемы","Диаграмма Ганта"].includes(props.tab))tasks.push(all(base+"/issues").then(x=>p.issues=x));
 if(props.tab==="Диаграмма Ганта")tasks.push(props.api(base+"/health").then(x=>p.health=x));
 if(["Команда","Канбан","Мои мероприятия","Риски"].includes(props.tab)&&workspace.permissions.includes("members:read"))tasks.push(all("workspaces/"+workspace.id+"/members").then(x=>p.members=x));
 if(props.tab==="Канбан"||props.tab==="Мои мероприятия")tasks.push(props.api(base+"/board").then(x=>p.board=x));
 if(props.tab==="Смета"&&permittedBudget(p))tasks.push(props.api(base+"/budget").then(x=>p.budget=x));
 await Promise.all(tasks);next[n.id]=p;
 }catch(e:any){if(e.status===423)next[n.id]={node:n,blocked:true};else errors.value++}}));
 projects.value=next;if(initial)opened.value=new Set(rows.value.map(n=>n.id));for(let i=0;i<4;i++)if(filters.value[i]&&!allNodes.value.has(filters.value[i]))setFilter(i,"");
 }catch(e:any){rows.value=[];roots.value=[];projects.value={};error.value=e.message||"Не удалось загрузить карту"}finally{busy.value=false}}
function edit(x:Row,kind=""){if(!x.project?.plan&&!x.project?.link)return;active.value={...x.project,item:x.id,kind,tab:"Дерево"}}
function openProject(p:Row,tab:string,card="",risk=""){if(!p.link)return;active.value={...p,tab,card,risk}}
async function close(){if(controller.value&&!await controller.value.leave())return;active.value=undefined;await load()}
async function leave(){return !controller.value||await controller.value.leave()}
defineExpose({leave,dirty:()=>controller.value?.dirty()||false});
function refresh(){if(!active.value)void load()}
onMounted(()=>{load(true);window.addEventListener("focus",refresh)});onUnmounted(()=>window.removeEventListener("focus",refresh));
function mayAdd(x:Row){return props.tab==="Дерево"&&!props.readonly&&x.project?.workspace?.status==="active"&&x.project.workspace.permissions.includes("structure:write")&&(x.kind==="task"||x.kind==="activity"&&(x.project.workspace.permissions.includes("members:write")||x.assignee_id===props.uid))}
function mayWrite(p:Row,right:string){return !props.readonly&&p.workspace?.status==="active"&&p.plan?.status==="active"&&p.workspace.permissions.includes(right)}
function person(p:Row,id:string){return p.members?.find((m:Row)=>m.account_id===id)?.display_name||"Без назначения"}
function scopeIssues(p:Row){return issuesForTask(p.issues||[],p.plan?.coverage||[],includedItems(p),taskFilter.value)}
const merged=computed(()=>{const items:Row[]=[],issues:Row[]=[],dependencies:Row[]=[],coverage:Row[]=[],conflicts:Row[]=[],outside:string[]=[],blocked:string[]=[],uncovered:string[]=[];
 for(const p of selectedProjects.value){if(!p.plan)continue;const local=includedItems(p);const allowedIds=new Set(local.map(x=>x.id));const risks=scopeIssues(p);const riskIds=new Set(risks.map((x:Row)=>x.id));
 for(const i of local)items.push({...i,name:i.kind==="subgoal"?p.node.title:i.name,project_name:p.node.title,project_id:p.node.id});
 for(const r of risks)issues.push({...r,project_name:p.node.title,project_id:p.node.id});
 dependencies.push(...p.plan.dependencies.filter((e:Row)=>allowedIds.has(e.depends_on_id)&&allowedIds.has(e.item_id)));coverage.push(...p.plan.coverage.filter((l:Row)=>allowedIds.has(l.milestone_id)&&riskIds.has(l.issue_id)));
 conflicts.push(...(p.health?.conflicts||[]).filter((e:Row)=>allowedIds.has(e.predecessor)&&allowedIds.has(e.successor)));outside.push(...(p.health?.outside||[]).filter((x:string)=>allowedIds.has(x)));blocked.push(...(p.health?.blocked||[]).filter((x:string)=>allowedIds.has(x)));uncovered.push(...(p.health?.uncovered||[]).filter((x:string)=>riskIds.has(x)));
 }return {plan:{items,dependencies,coverage},issues,health:{conflicts,outside,blocked,uncovered}}});
function openMerged(id:string,kind=""){const x=merged.value.plan.items.find(x=>x.id===id);if(x)edit({...x,project:projects.value[x.project_id]},kind)}
function openRisk(r:Row){const p=projects.value[r.project_id];if(p)openProject(p,"Риски","",r.id)}
function canLink(t:Row,r:Row){return t.project_id===r.project_id&&mayWrite(projects.value[t.project_id]||{},"issues:write")}
function canCreate(a:Row){const p=projects.value[a.project_id];return !!p&&mayWrite(p,"structure:write")&&(p.workspace.permissions.includes("members:write")||a.assignee_id===props.uid)}
async function coverage(m:Row,risk:string){if(busy.value)return;const p=projects.value[m.project_id];const r=merged.value.issues.find(x=>x.id===risk);if(!p||!r||!canLink(m,r))return;
 const ids=p.plan.coverage.filter((l:Row)=>l.milestone_id===m.id).map((l:Row)=>l.issue_id);const next=ids.includes(risk)?ids.filter((x:string)=>x!==risk):[...ids,risk];
 busy.value=true;let message="";try{await props.api("plans/"+p.link.plan_id+"/coverage","PUT",{milestone_id:m.id,issue_ids:next,version:m.version})}catch(e:any){message=e.message}finally{busy.value=false}await load();if(message)error.value=message}
const showPlanned=ref<boolean|null>(null),showDone=ref<boolean|null>(null),dragged=ref<Row>();
async function dropStage(stage:string){
 const x=dragged.value;dragged.value=undefined;
 if(!x||!x.can_report||props.readonly||busy.value)return;
 if(x.kanban_stage==="reporting"&&stage==="acceptance"){openProject(x.project,"Канбан",x.id);return}
 if(x.kanban_stage!=="implementation"||stage!=="reporting")return;
 busy.value=true;let message="";
 try{await props.api("plans/"+x.project.link.plan_id+"/cards/"+x.id+"/transition","POST",{version:x.version,stage:"reporting"})}
 catch(e:any){message=e.message||"Не удалось изменить стадию"}
 finally{busy.value=false}
 await load();if(message)error.value=message;
}

const cards=computed(()=>selectedProjects.value.flatMap(p=>{if(!p.board?.enabled)return [];const ids=new Set(includedItems(p).map(i=>i.id));return p.board.cards.filter((c:Row)=>ids.has(c.id)).map((c:Row)=>({...c,project:p}))}));
function cardsFor(stage:string){return cards.value.filter(c=>c.kanban_stage===stage&&((stage==="planned"?showPlanned.value:stage==="done"?showDone.value:true)??c.project.board.stages.includes(stage)))}
const displayedStages=computed(()=>stages.filter(s=>s==="planned"?(showPlanned.value??selectedProjects.value.some(p=>p.board?.stages.includes(s))):s==="done"?(showDone.value??selectedProjects.value.some(p=>p.board?.stages.includes(s))):true));
const myItems=computed<Row[]>(()=>selectedProjects.value.flatMap(p=>includedItems(p).filter(x=>x.kind==="activity"&&x.assignee_id===props.uid).map(x=>({...x,project:p}))));
const team=computed(()=>{const out=new Map<string,Row>();for(const p of selectedProjects.value){if(!p.plan)continue;const activities=includedItems(p).filter(x=>x.kind==="activity");for(const m of membersForTask(p.members||[],activities,taskFilter.value)){const assigned=activities.filter(x=>x.assignee_id===m.account_id);const prev=out.get(m.account_id)||{...m,projects:[],activities:0};prev.projects.push({name:p.node.title,project:p,count:assigned.length});prev.activities+=assigned.length;out.set(m.account_id,prev)}}return [...out.values()].sort((a,b)=>a.display_name.localeCompare(b.display_name,"ru"))});
const legacy=computed(()=>selectedProjects.value.flatMap(p=>(p.budget?.legacy||[]).filter((l:Row)=>!taskFilter.value||includedItems(p).some(x=>x.id===l.id&&x.kind!=="subgoal")).map((l:Row)=>({...l,project:p}))));
</script>
<template>
<section class="portfolio">
 <header class="portfolio-heading"><div><h1>{{title}}</h1><p>{{selection?'Выбранная ветвь карты':'Вся доступная карта'}}</p></div><button class="portfolio-refresh" :disabled="busy" @click="load()">Обновить</button></header>
 <div class="scope-filters"><label v-for="(level,i) in levels" :key="i" v-show="options(i).length||filters[i]">{{level}}<select :aria-label="level" :value="filters[i]" @change="setFilter(i,($event.target as HTMLSelectElement).value)"><option value="">Все</option><option v-for="n in options(i)" :key="n.id" :value="n.id">{{n.title}}</option></select></label><button @click="filters=['','','','']" :disabled="!selection">Вся карта</button></div>
 <div class="portfolio-stats" :class="{withbudget:totals.eligible}"><div><small>Проекты</small><strong>{{counts.projects}}</strong></div><div><small>Мероприятия</small><strong>{{counts.activities}}</strong></div><div><small>Вехи</small><strong>{{counts.milestones}}</strong></div><div v-if="totals.eligible"><small>Плановая смета · {{totals.eligible}} доступных проектов</small><strong>{{money(totals.value)}}</strong><small>Факт: {{money(totals.actual)}}</small></div></div>
 <p v-if="error" role="alert">{{error}}</p><p v-if="errors" class="warn">Не удалось обновить часть проектов: {{errors}}. Нажмите «Обновить».</p><p v-if="busy">Загрузка доступных проектов…</p>
 <template v-if="treeTab">
 <div class="portfolio-tools"><label class="portfolio-search"><Ic n="search"/><input v-model="query" placeholder="Поиск по карте и мероприятиям" aria-label="Поиск по иерархии"/></label><button @click="expand()">Развернуть всё</button><button @click="opened=new Set()">Свернуть всё</button></div>
 <div v-if="tab==='Смета'&&legacy.length" class="warn legacy-cost"><b>Старые сметы вне мероприятий (не включены в итоги)</b><p>Перенесите нужные суммы в мероприятия вручную. Исходные записи сохранены.</p><div v-for="x in legacy" :key="x.id">{{x.project.node.title}} · {{x.name}} — {{money(x.planned)}} / факт {{money(x.actual)}}<small v-for="(r,i) in x.purchases" :key="i"> · {{r.name}}: {{money(r.amount)}}</small></div></div>
 <div class="portfolio-grid" v-if="visible.length"><div class="portfolio-row portfolio-table-head"><span>Структура</span><span>Срок / статус</span><span>Накопительная смета</span><span></span></div>
  <div v-for="x in visible" :key="x.id" class="portfolio-row" :class="'portfolio-'+x.kind">
   <div class="portfolio-node" :style="{'--depth':x.depth}"><button class="tree-toggle" v-if="x.children" :aria-expanded="opened.has(x.id)" @click="toggle(x.id)"><Ic :n="opened.has(x.id)?'down':'right'"/></button><span v-else class="tree-spacer"/><span class="portfolio-icon"><Ic v-if="x.kind!=='milestone'" :n="x.kind==='group'?'folder':x.kind==='project'?'grid':x.kind==='task'?'target':'check'"/><span v-else class="diamond"/></span><button v-if="['task','activity','milestone'].includes(x.kind)" class="tree-name" @click="edit(x)">{{x.name}}</button><b v-else>{{x.title}}</b></div>
   <div class="portfolio-date"><small v-if="x.project?.blocked">Заблокирован</small><template v-else><span>{{x.end||'—'}}</span><small v-if="x.status">{{state[x.status]}}</small></template></div>
   <div v-if="x.budget||('budget_planned' in x&&x.kind!=='milestone')" class="portfolio-money"><strong>{{money(x.budget?.planned??x.budget_planned)}}</strong><small v-if="x.budget">{{x.budget.count}} доступных проектов</small><small v-if="tab==='Смета'">Факт {{money(x.budget?.actual??x.budget_actual)}}</small><small v-for="(r,i) in (x.purchases||[])" :key="i">{{r.name}} · {{money(r.amount)}}</small></div><span v-else></span>
   <button v-if="mayAdd(x)" class="tree-add" @click="edit(x,x.kind==='task'?'activity':'milestone')">＋ {{x.kind==='task'?'Мероприятие':'Веха'}}</button><button v-else-if="x.project?.blocked&&x.project?.link" class="tree-add" @click="edit(x)">Дилтс</button><span v-else></span>
  </div>
 </div><p v-if="!busy&&!visible.length&&!error">Нет доступных элементов.</p>
 </template>
 <template v-else-if="tab==='Канбан'">
 <div class="board-controls portfolio-tools"><label><input type="checkbox" :checked="displayedStages.includes('planned')" @change="showPlanned=($event.target as HTMLInputElement).checked"/> Запланировано</label><label><input type="checkbox" :checked="displayedStages.includes('done')" @change="showDone=($event.target as HTMLInputElement).checked"/> Завершено</label><span class="muted">Нажмите карточку для отчёта или приёмки</span></div>
 <div class="global-kanban"><section v-for="stage in displayedStages" :key="stage" class="global-kanban-column" :style="color(stages.indexOf(stage))" @dragover.prevent @drop.prevent="dropStage(stage)"><h3>{{stageNames[stage]}} <small>{{cardsFor(stage).length}}</small></h3><button class="global-kanban-card" v-for="x in cardsFor(stage)" :key="x.id" :draggable="!readonly&&x.can_report&&['implementation','reporting'].includes(stage)" @dragstart="dragged=x" @dragend="dragged=undefined" @click="openProject(x.project,'Канбан',x.id)"><small>{{x.project.node.title}}</small><b>{{x.name}}</b><span>{{person(x.project,x.assignee_id)}}</span><small>{{x.start||'—'}} — {{x.end||'—'}}</small><span v-if="x.rework_flag" class="warn">На доработке</span><span v-if="x.overdue" class="late">Просрочено</span></button></section></div>
 <div class="global-project-actions" v-for="p in selectedProjects" :key="p.node.id"><span>{{p.node.title}}</span><button v-if="p.link" @click="openProject(p,'Канбан')">{{p.blocked?'Дилтс':p.board?.enabled?'Настройки и история доски':'Открыть / включить Канбан'}}</button></div>
 </template>
 <template v-else-if="tab==='Задачи и проблемы'||tab==='Диаграмма Ганта'">
 <PlanViews :plan="merged.plan" :issues="merged.issues" :health="merged.health" :tab="tab" :uid="uid" :global="true" :editable="true" :create="true" :can-link="canLink" :can-create="canCreate" :busy="busy" @item="openMerged" @risk="openRisk" @coverage="coverage" @add="(id:string)=>openMerged(id,'milestone')" @risks="emit('section','Риски')"/>
 </template>
 <template v-else-if="tab==='Риски'">
 <div v-for="p in selectedProjects" :key="p.node.id" class="global-list-group"><div class="tree-heading"><h2>{{p.node.title}}</h2><button v-if="mayWrite(p,'issues:write')&&!taskFilter" @click="openProject(p,'Риски','','new')">＋ Риск</button></div><p v-if="p.blocked">План заблокирован</p><p v-else-if="!scopeIssues(p).length">Нет рисков в выбранной области.</p><button class="global-list-row" v-for="r in scopeIssues(p)" :key="r.id" @click="openProject(p,'Риски','',r.id)"><b>{{r.name}}</b><span>{{severityNames[r.severity]}}</span><span>{{state[r.status]}}</span><small>{{person(p,r.owner_id)}}</small></button></div>
 </template>
 <template v-else-if="tab==='Команда'">
 <p v-if="!busy&&!team.length">Нет сотрудников в выбранной области.</p><div class="global-list-group" v-for="m in team" :key="m.account_id"><div class="tree-heading"><h2>{{m.display_name}}</h2><small>Мероприятий: {{m.activities}}</small></div><button v-for="p in m.projects" :key="p.project.node.id" class="global-list-row" @click="openProject(p.project,'Команда')"><b>{{p.name}}</b><span>{{p.count}} мер.</span><Ic n="right"/></button></div>
 </template>
 <template v-else-if="tab==='Мои мероприятия'">
 <p v-if="!busy&&!myItems.length">Нет назначенных вам мероприятий.</p><button v-for="x in myItems" :key="x.id" class="global-list-row my-row" @click="x.project.board?.enabled?openProject(x.project,'Канбан',x.id):edit(x)"><div><small>{{x.project.node.title}}</small><b>{{x.name}}</b></div><span>{{state[x.status]}}</span><span>{{x.end||'Без срока'}}</span><Ic n="right"/></button>
 </template>
 <template v-if="active"><div class="execution-scrim" @click="close"></div><section class="execution-drawer" :class="{'wide-execution':active.tab!=='Дерево'}" role="dialog" aria-label="Редактор исполнения" @keydown.esc.stop="close"><div class="drawer-heading"><div><small>{{active.blocked?"План заблокирован":active.node.title}}</small><h2>{{active.kind?'Новый элемент':active.tab==='Дерево'?'Карточка элемента':active.tab}}</h2></div><button class="drawer-close" aria-label="Закрыть редактор" @click="close"><Ic n="x"/></button></div><Planner ref="controller" :workspace="active.workspace" :api="api" :readonly="readonly" :uid="uid" :org-role="orgRole" :timezone="timezone" :harada-clean="true" :initial="active.link.plan_id" :initial-tab="active.tab" :initial-item="active.item" :initial-add="active.kind" :initial-card="active.card" :initial-risk="active.risk" :editor-only="true" @close="close"/></section></template>
</section>
</template>
