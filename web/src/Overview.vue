<script setup lang="ts">
import {computed,ref,nextTick,watch} from "vue"
import {type Row,day,shortDate,initials,color,stages,stageNames} from "./ui"
import Ic from "./Icon.vue"
import MeterBar from "./Progress.vue"
const p=defineProps<{plan:Row,health:Row,issues:Row[],members:Row[],role:string,timezone:string}>()
const emit=defineEmits(["item","risk","card","refresh","board"])
const items=computed<Row[]>(()=>p.plan.items)
const goals=computed(()=>items.value.filter(x=>x.kind==='subgoal'))
const events=computed(()=>items.value.filter(x=>x.kind==='activity'))
const groups=computed(()=>stages.map(s=>events.value.filter(x=>x.kanban_stage===s)))
function orgDay(){
  const timezone=p.timezone
  const parts=new Intl.DateTimeFormat("sv-SE",{timeZone:timezone,year:"numeric",month:"2-digit",day:"2-digit"})
  return parts.format(new Date())
}
const today=ref(orgDay())
watch(()=>p.plan,()=>{today.value=orgDay()})
const late=computed(()=>events.value.filter(x=>x.overdue && x.kanban_stage==='reporting'))
const gaps=computed(()=>p.issues.filter(x=>p.health.uncovered.includes(x.id)))
const soon=computed(()=>items.value.filter(x=>{
 const d=day(x.end||x.start)-day(today.value)
 return x.kind==='milestone'&&x.status!=='done'&&d>=0&&d<=7
}).sort((a,b)=>day(a.end||a.start)-day(b.end||b.start)))
const kpis=computed(()=>[
 {title:"Просрочено",sub:"Нет отчёта к сроку",items:late.value,icon:"clock",c:4},
 {title:"Без вех",sub:"Открытые проблемы",items:gaps.value,icon:"alert",c:2},
 p.role==="org_admin"?{title:"На приёмке",sub:"Ожидают решения",items:groups.value[4],icon:"check",c:5}:
 p.role==="org_manager"?{title:"Проблемы",sub:"Все открытые",items:p.issues.filter(x=>x.status!=="resolved"),icon:"list",c:3}:
 {title:"Ближайшие вехи",sub:"Сегодня и следующие 7 дней",items:soon.value,icon:"calendar",c:3}])
const box=ref<HTMLElement>(),key=ref(""),person=ref("")
const detail=computed(()=>{
 const goal=goals.value.find(x=>x.id===key.value)
 if(goal)return {title:goal.name,items:items.value.filter(x=>x.parent_id===goal.id)}
 if(key.value==="goals")return {title:"Подцели",items:goals.value}
 const i=stages.indexOf(key.value)
 if(i>=0)return {title:stageNames[i],items:groups.value[i]}
 return kpis.value.find(k=>k.title===key.value)||{title:"Требуют внимания",items:[...late.value,...gaps.value,...(p.role==="org_admin"?groups.value[4]:[]),...soon.value]}
})
const owner=(x:Row)=>x.assignee_id||x.owner_id||"-"
const visible=computed(()=>detail.value.items.filter(x=>!person.value||person.value===owner(x)))
const name=(x:Row)=>p.members.find(m=>m.account_id===owner(x))?.display_name||"Без назначения"
function drill(id:string){key.value=id;person.value="";nextTick(()=>{box.value?.focus({preventScroll:true});box.value?.scrollIntoView({block:"nearest"})})}
function open(x:Row){
 if(!x.kind)emit("risk",x)
 else if(x.kind==="activity"&&p.plan.kanban_enabled)emit("card",x.id)
 else emit("item",x.id)
}
</script>
<template>
<div class="overview">
<div class="between wrap dselect"><h2>Обзор плана</h2><button class="link" @click="emit('refresh')"><Ic n="calendar"/>{{shortDate(today)}} · Обновить</button></div>
<div class="metrics">
<button class="metric hero" @click="drill('goals')"><span>Прогресс плана</span><strong>{{Math.round(plan.progress)}}%</strong><span class="meter"><i :style="{width:plan.progress+'%'}"></i></span><small>{{events.filter(x=>x.status==='done').length}} из {{events.length}} мероприятий завершено</small></button>
<button v-for="k in kpis" :key="k.title" class="metric" :class="{picked:key===k.title}" :style="color(k.c)" @click="drill(k.title)"><span class="between">{{k.title}}<span class="symbol"><Ic :n="k.icon"/></span></span><strong>{{k.items.length}}</strong><small>{{k.sub}}</small></button>
</div>
<div class="dashsplit">
<section class="box follow" ref="box" tabindex="-1">
<div class="between wrap"><h3>{{detail.title}} <small>· {{visible.length}}</small></h3><button v-if="key||person" @click="drill('')" class="link">Сбросить</button></div>
<div class="filterrow"><select v-model="person" aria-label="Ответственный"><option value="">Все ответственные</option><option value="-">Без назначения</option><option v-for="m in members" :key="m.account_id" :value="m.account_id">{{m.display_name}}</option></select></div>
<div class="actionlist"><p class="muted" v-if="!visible.length">В этой выборке нет элементов.</p>
<button v-for="x in visible" :key="x.id" class="detailrow" @click="open(x)">
<span class="avatar">{{owner(x)==='-'?'–':initials(name(x))}}</span>
<span class="col grow"><b>{{x.name}}</b><small>{{name(x)}} · {{!x.kind?'Проблема':x.kind==='milestone'?'Веха':x.kind==='activity'?'Мероприятие':x.kind==='task'?'Задача':'Подцель'}}</small></span>
<span :class="{late:x.overdue}">{{x.kind?shortDate(x.end||x.start):health.uncovered.includes(x.id)?'Без вех':'Открыта'}}</span><Ic n="right"/></button></div>
</section>
<div class="dashright">
<section class="box"><div class="between"><h3>Исполнение</h3><button class="link" @click="emit('board')">На доску <Ic n="right"/></button></div>
<template v-if="plan.kanban_enabled">
<div class="stagestrip"><i v-for="(g,i) in groups" :key="i" :style="{...color(i),background:'var(--accent)',flex:g.length}"></i></div>
<button class="stageitem" v-for="(g,i) in groups" :key="i" :style="color(i)" @click="drill(stages[i])"><i></i>{{stageNames[i]}}<b>{{g.length}}</b></button></template>
<p v-else class="muted">Канбан ещё не включён.</p></section>
<section class="box"><h3>Подцели</h3><p v-if="!goals.length" class="muted">Подцелей пока нет.</p><button class="subline" v-for="g in goals" :key="g.id" :style="color(g.slot)" @click="drill(g.id)">{{g.name}}<MeterBar :value="g.progress"/></button></section>
</div></div></div>
</template>
