<script setup lang="ts">
import {computed,ref,nextTick,watch,onMounted,onUnmounted} from "vue"
import {type Row,day,color} from "./ui"
import Ic from "./Icon.vue"
const p=defineProps<{plan:Row,issues:Row[],health:Row,tab:string,uid:string,editable:boolean,create:boolean,busy:boolean,global?:boolean,canLink?:(t:Row,r:Row)=>boolean,canCreate?:(a:Row)=>boolean}>()
const emit=defineEmits(["item","risk","coverage","add","risks"])
const matrix=computed(()=>p.tab==="Задачи и проблемы")
const query=ref("")
const search=computed(()=>query.value.trim().toLocaleLowerCase("ru"))
const branch=ref(""),filter=ref(""),zoom=ref(false),baseline=ref(true)
const nodes=computed<Row[]>(()=>p.plan.items)
const byId=computed(()=>new Map(nodes.value.map(x=>[x.id,x])))
function ancestor(x:Row|undefined,kind:string){
 while(x&&x.kind!==kind)x=byId.value.get(x.parent_id)
 return x
}
const goals=computed(()=>nodes.value.filter(x=>x.kind==="subgoal"))
const tasks=computed(()=>nodes.value.filter(x=>x.kind==="task"))
const risks=computed(()=>p.issues)
const coverage=computed(()=>{
 const cells=new Map<string,Map<string,Row[]>>()
 const counts=new Map<string,number>(),width=new Map<string,number>()
 const active=new Set(p.issues.filter(r=>r.status!=="resolved").map(r=>r.id))
 for(const link of p.plan.coverage){
  const m=byId.value.get(link.milestone_id),t=ancestor(m,"task"),id=link.issue_id
  if(!m||!t)continue
  if(!cells.has(t.id))cells.set(t.id,new Map())
  const row=cells.get(t.id)!
  if(!row.has(id)){
   row.set(id,[])
   if(active.has(id)){
    counts.set(id,(counts.get(id)||0)+1)
    width.set(t.id,(width.get(t.id)||0)+1)
   }
  }
  row.get(id)!.push(m)
 }
 return {cells,counts,width}
})
const marksAt=(t:Row,r:Row)=>coverage.value.cells.get(t.id)?.get(r.id)||[]
const count=(r:Row)=>coverage.value.counts.get(r.id)||0
const width=(t:Row)=>coverage.value.width.get(t.id)||0
const columnTone=(r:Row)=>r.status==="resolved"?"past":count(r)>1?"shared":!count(r)?"gapissue":""
function cellTone(t:Row,r:Row){
 if(r.status==="resolved")return "past"
 if(!marksAt(t,r).length)return ""
 return width(t)>1?(count(r)>1?"both":"spread"):columnTone(r)
}
function matches(x:Row){
 if(!matrix.value&&search.value&&!x.name.toLocaleLowerCase("ru").includes(search.value))return false
 if(branch.value&&ancestor(x,"subgoal")?.id!==branch.value)return false
 if(filter.value==="mine")return x.assignee_id===p.uid
 if(filter.value==="open")return x.status!=="done"
 if(filter.value==="risk")return width(ancestor(x,"task")||{})>0
 return true
}
const rows=computed(()=>tasks.value.filter(matches))
const dialog=ref<HTMLDialogElement>(),task=ref<Row>(),issue=ref<Row>()
function allowed(t:Row,r:Row){return p.editable&&(!p.canLink||p.canLink(t,r))}
function connect(t:Row,r:Row){if(!allowed(t,r))return;task.value=t;issue.value=r;dialog.value?.showModal()}
const acts=computed(()=>nodes.value.filter(x=>x.parent_id===task.value?.id&&x.kind==="activity"))
const linked=(m:Row)=>marksAt(task.value!,issue.value!).some(x=>x.id===m.id)
function toggle(m:Row){
 dialog.value?.close()
 emit("coverage",m,issue.value!.id)
}
const dated=computed(()=>nodes.value.filter(x=>(x.start||x.end||x.baseline?.start||x.baseline?.end)&&matches(x)).sort((a,b)=>start(a)-start(b)))
const start=(x:Row)=>day(x.start||x.end||x.baseline?.start||x.baseline?.end)
const axis=computed(()=>{
 const points=dated.value.flatMap(x=>[x.start,x.end,x.baseline?.start,x.baseline?.end]).filter(Boolean).map(day)
 const first=Math.min(...points),days=Math.max(...points)-first+1
 const step=Math.max(1,Math.ceil(days/(zoom.value?22:10)))
 const ticks=points.length?Array.from({length:Math.ceil(days/step)},(_,i)=>new Date((first+i*step)*86400000).toISOString().slice(0,10)):[]
 return {ticks,first,span:step*ticks.length}
})
function bar(x:Row,pin=false){
 const scale=100/axis.value.span
 const left=(start(x)-axis.value.first)*scale
 const width=(day(x.end||x.start)-start(x)+1)*scale
 return pin?{left:left+width-scale/2+"%"}:{left:left+"%",width:width+"%"}
}
const conflicts=computed(()=>new Set(p.health.conflicts.flatMap((e:Row)=>[e.predecessor,e.successor])))
const predecessors=computed(()=>{
 const map=new Map<string,string[]>()
 for(const edge of p.plan.dependencies){
   if(!map.has(edge.item_id))map.set(edge.item_id,[])
   const name=byId.value.get(edge.depends_on_id)?.name
   if(name)map.get(edge.item_id)!.push(name)
 }
 return map
})
const before=(x:Row)=>predecessors.value.get(x.id)?.join(", ")
const outside=computed(()=>new Set(p.health.outside))

// Long plans use a fixed-height window. The calendar always spans all filtered rows.
const viewport=ref<HTMLDivElement>()
const rowHeight=112
const top=ref(0),height=ref(window.innerHeight)
const windowed=computed(()=>dated.value.length>60)
const first=computed(()=>windowed.value?Math.max(0,Math.floor(top.value/rowHeight)-5):0)
const end=computed(()=>windowed.value?Math.min(dated.value.length,first.value+Math.ceil(height.value/rowHeight)+12):dated.value.length)
const visible=computed(()=>dated.value.slice(first.value,end.value))
function resize(){height.value=window.innerHeight}
onMounted(()=>window.addEventListener("resize",resize))
onUnmounted(()=>window.removeEventListener("resize",resize))
watch([dated,matrix],()=>{
 top.value=0
 if(viewport.value)viewport.value.scrollTop=0
})
function move(e:KeyboardEvent,index:number){
 const box=viewport.value
 if(!box)return
 const target:Record<string,number>={ArrowDown:index+1,ArrowUp:index-1,Home:0,End:dated.value.length-1}
 if(!(e.key in target))return
 e.preventDefault()
 const i=Math.max(0,Math.min(target[e.key],dated.value.length-1))
 if(windowed.value){
   box.scrollTop=Math.max(0,i*rowHeight-box.clientHeight/2+rowHeight)
   top.value=box.scrollTop
 }
 nextTick(()=>{
   const button=box.querySelector<HTMLButtonElement>('[data-index="'+i+'"]')
   box.scrollIntoView({block:"nearest",inline:"nearest"})
   button?.focus({preventScroll:true})
   button?.scrollIntoView({block:"nearest",inline:"nearest"})
 })
}
</script>
<template>
<div class="between wrap filters"><h2>{{matrix?tab:'Диаграмма Ганта'}}</h2>
<div class="row wrap">
<input v-if="!matrix" type="search" aria-label="Поиск на диаграмме" placeholder="Поиск по названию" v-model="query"/>
<select v-if="!p.global" aria-label="Подцель" v-model="branch"><option value="">Все подцели</option><option v-for="g in goals" :key="g.id" :value="g.id">{{g.name}}</option></select>
<select aria-label="Отбор" v-model="filter"><option value="">Все</option><option value="mine">Мои</option><option value="open">Незавершённые</option><option value="risk">С открытыми проблемами</option></select>
<button v-if="matrix" class="link" @click="emit('risks')">Реестр рисков <Ic n="right"/></button>
<button v-else class="link" @click="zoom=!zoom">{{zoom?'Уменьшить':'Увеличить'}}</button></div></div>
<template v-if="matrix">
<div class="matrixlegend"><span class="spread"><i></i>Задача решает несколько проблем</span><span class="shared"><i></i>Проблему решают несколько задач</span><span class="both"><i></i>Оба случая</span><span class="gapissue"><i></i>Без вех</span><span class="past"><i></i>Решена</span></div>
<p class="flag" v-if="!risks.length">Добавьте проблемы в реестр рисков.</p>
<p class="info" v-if="!rows.length">Нет задач для отображения.</p>
<div class="gridbox" v-if="risks.length&&rows.length">
<table class="coverage" :style="{'--issues':risks.length}" aria-label="Задачи и проблемы">
<thead><tr><th scope="col" class="corner"><b>Задачи</b><small>{{rows.length}} из {{tasks.length}}</small></th>
<th scope="col" v-for="r in risks" :key="r.id" :class="columnTone(r)">
<button @click="emit('risk',r)" class="axis"><b>{{r.name}}</b><small v-if="p.global">{{r.project_name}}</small><small>{{r.status==='resolved'?'Решена':count(r)?'Задач · '+count(r):'Без вех'}}</small></button>
</th></tr></thead>
<tbody><tr v-for="t in rows" :key="t.id">
<th scope="row" :class="{spread:width(t)>1}"><button class="axis" @click="emit('item',t.id)"><small>{{byId.get(t.parent_id)?.name}}</small><b>{{t.name}}</b><small class="rowbadge" v-if="width(t)>1">Проблем · {{width(t)}}</small></button></th>
<td v-for="r in risks" :key="r.id" :class="cellTone(t,r)">
<div v-if="marksAt(t,r).length" class="cellfilled">
<button v-for="m in marksAt(t,r)" :key="m.id" @click="emit('item',m.id)" class="markpill" :title="byId.get(m.parent_id)?.name"><i class="diamond"></i><span>{{m.name}}</span></button>
<button v-if="allowed(t,r)" class="celladd" @click="connect(t,r)" :aria-label="'Изменить связи — '+t.name+' · '+r.name"><Ic n="edit"/></button></div>
<button v-else-if="allowed(t,r)" class="cellzero" @click="connect(t,r)" :aria-label="'Связать вехи — '+t.name+' · '+r.name"><span>—</span><Ic n="plus"/></button><span v-else class="cellzero">—</span>
</td></tr></tbody></table></div>
<dialog ref="dialog"><template v-if="task&&issue">
<div class="between"><h2>{{task.name}}</h2><button @click="dialog?.close()" aria-label="Закрыть"><Ic n="x"/></button></div>
<p>Проблема «{{issue.name}}»</p><p v-if="!acts.length">Сначала добавьте мероприятие в задачу.</p>
<div v-for="a in acts" :key="a.id"><h3>{{a.name}}</h3>
<div class="between" v-for="m in nodes.filter(x=>x.parent_id===a.id)" :key="m.id"><span>{{m.name}}</span>
<button class="link" :disabled="busy" @click="toggle(m)">{{linked(m)?'Отвязать':'Связать'}}</button></div>
<button class="link" v-if="create&&(!p.canCreate||p.canCreate(a))" @click="dialog?.close();emit('add',a.id)">Создать веху и затем вернуться к связям</button></div>
</template></dialog>
</template>
<template v-else>
<div class="info row wrap"><b>Элементов · {{dated.length}}</b><span><i class="swatch"></i>План</span><span><i class="diamond"></i>Веха</span><label><input type="checkbox" v-model="baseline">Показывать baseline</label></div>
<p v-if="!dated.length" class="box">Нет элементов с датами. Укажите даты в дереве или измените фильтр.</p>
<div v-else ref="viewport" class="gridbox timeline" @scroll="top=viewport?.scrollTop||0">
<table class="gantt" aria-label="Диаграмма Ганта. На названиях используйте стрелки вверх и вниз, Home и End" :aria-rowcount="dated.length+1" :class="{zoom,windowed}" :style="{'--ticks':axis.ticks.length}">
<thead><tr><th>Элемент и сроки</th><th><div class="days"><span v-for="d in axis.ticks" :key="d" :title="d">{{d.split('-').reverse().slice(0,2).join('.')}}</span></div></th></tr></thead>
<tbody>
<tr v-if="first" class="spacer" aria-hidden="true"><td colspan="2" :style="{height:first*rowHeight+'px'}"></td></tr>
<tr v-for="(x,index) in visible" :aria-rowindex="first+index+2" :key="x.id" :style="color(ancestor(x,'subgoal')?.slot||0)">
<th><div class="summary"><button class="line txt" :title="x.name" :data-index="first+index" @keydown="move($event,first+index)" @click="emit('item',x.id)">{{x.name}}</button>
<small v-if="p.global" class="subtxt">{{x.project_name}}</small><small class="subtxt" :class="{late:x.overdue||conflicts.has(x.id),warn:outside.has(x.id)}">{{x.start||'…'}} — {{x.end||'…'}}</small>
<small v-if="before(x)" :title="before(x)" :class="{late:conflicts.has(x.id)}" class="subtxt">← {{before(x)}}</small>
<small v-if="baseline&&x.delta_days?.start" class="subtxt">Сдвиг начала · {{x.delta_days.start}} дн.</small>
<small v-if="baseline&&x.delta_days?.end" class="subtxt">Сдвиг окончания · {{x.delta_days.end}} дн.</small></div></th>
<td class="trackcell" :class="{clash:conflicts.has(x.id)}"><div class="track">
<i v-if="baseline&&(x.baseline?.start||x.baseline?.end)" class="ghostbar" :title="[x.baseline.start,x.baseline.end].join(' — ')" :style="bar(x.baseline)"></i>
<button v-if="x.start||x.end" :aria-label="x.name" @click="emit('item',x.id)" :class="x.kind==='milestone'?'pin':'period'" :style="bar(x,x.kind==='milestone')"><i v-if="x.kind==='milestone'"></i></button>
</div></td></tr>
<tr v-if="end<dated.length" class="spacer" aria-hidden="true"><td colspan="2" :style="{height:(dated.length-end)*rowHeight+'px'}"></td></tr>
</tbody></table></div>
</template></template>
<style scoped>
.clash{--accent:#ce3152;--ink:#ce3152}.days{grid-template-columns:repeat(var(--ticks),1fr)}.track{background:linear-gradient(to right,#eef0f6 1px,transparent 1px) 0 0/calc(100% / var(--ticks)) 100%}
.timeline{overflow-anchor:none;scroll-margin-block:12px}
.timeline .windowed tbody th{padding:0 12px}
.windowed .summary{height:111px;padding:8px 0;overflow:auto}
.windowed .summary>*{margin-top:0;line-height:19px}
.windowed .summary button{scroll-margin-top:60px}
.timeline .gantt .spacer td{padding:0;border:0;position:static;box-shadow:none}
.period,.ghostbar{min-width:3px}dialog>div{margin:16px 0}dialog .between{padding:9px 0}.gantt.zoom{min-width:1650px}
</style>
