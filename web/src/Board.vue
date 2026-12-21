<script setup lang="ts">
import { nextTick, onMounted, ref, watch, computed } from "vue";
import {color,stages} from "./ui";
type Row=Record<string,any>;
const props=defineProps<{api:(p:string,m?:string,b?:unknown)=>Promise<any>,plan:Row,members:Row[],readonly:boolean,manager:boolean,initialCard?:string}>();
const emit=defineEmits(["reload","blocked","revoked"]);
const board=ref<Row>(), selected=ref<Row>(), reports=ref<Row[]>([]), history=ref<Row[]>([]), attachments=ref<Row[]>([]);
const text=ref(""), reason=ref(""), days=ref(1), files=ref<string[]>([]), error=ref(""), busy=ref(false), dragged=ref(""), showHistory=ref(false), shared=ref(false);
const names:Row={planned:"Запланировано",initiation:"Инициация",implementation:"Реализация",reporting:"Отчётность",acceptance:"Приёмка",done:"Завершено"};
const base=()=> "plans/"+props.plan.id;
const cardPath=(x:Row)=>base()+"/cards/"+x.id;
const name=(id:string)=>props.members.find(m=>m.account_id===id)?.display_name||"Без назначения";
const writable=computed(()=>!props.readonly&&props.plan.status==="active");
async function refresh(){board.value=await props.api(base()+"/board"); if(selected.value){const x=board.value!.cards.find((r:Row)=>r.id===selected.value!.id); selected.value=x;}}
async function run(fn:()=>Promise<void>){if(busy.value)return;busy.value=true;error.value="";try{await fn()}catch(e:any){error.value=e.message;if(e.status===423){board.value=undefined;selected.value=undefined;reports.value=[];history.value=[];emit("blocked",props.plan.id)}else if([401,403,404].includes(e.status)){board.value=undefined; selected.value=undefined;reports.value=[];history.value=[];emit("revoked")}else if(e.status===409){await refresh().catch(()=>{}); error.value="Версия карточки изменилась. Проверьте обновлённые данные."}}finally{busy.value=false}}
onMounted(async()=>{await run(refresh);const target=board.value?.cards?.find((x:Row)=>x.id===props.initialCard);if(target)open(target)});watch(()=>props.plan.revision,revision=>{if(!busy.value&&revision!==board.value?.revision)run(refresh)});
function enable(){if(confirm("Включить контур исполнения? Статусы мероприятий будут меняться только на доске."))run(async()=>{await props.api(base(),"PATCH",{version:props.plan.version,kanban_enabled:true});await refresh();emit("reload")})}
function visibility(key:string,val:boolean|null){run(async()=>{const scope=shared.value?"workspace":"personal";await props.api(base()+"/board/settings","PATCH",{version:board.value!.settings[scope].version,scope,[key]:val});await refresh()})}
async function loadReports(x:Row){reports.value=(await props.api(cardPath(x)+"/report?limit=100")).items}
const cardPanel=ref<HTMLElement>()
const dirty=computed(()=>!!selected.value&&!!(text.value.trim()||files.value.length||reason.value.trim()))
function leave(){
 if(!dirty.value)return true
 if(busy.value)return false
 return confirm("Отбросить несохранённый текст и выбор вложений? Нажмите «Отмена», чтобы продолжить редактирование.")
}
function closeCard(){
 if(!leave())return
 selected.value=undefined; text.value="";reason.value="";files.value=[]
}
defineExpose({leave,dirty})
function open(x:Row){
 if(x.id===selected.value?.id&&dirty.value){cardPanel.value?.scrollIntoView({block:"center"});return}
 if(!leave())return
 selected.value=x;nextTick(()=>cardPanel.value?.scrollIntoView({block:'nearest'}));text.value=""; reason.value=""; days.value=1;files.value=[];attachments.value=[];reports.value=[];run(async()=>{await loadReports(x);await loadAttachments(x)})}
async function loadAttachments(x:Row){attachments.value=[];if(writable.value&&x.can_report&&x.kanban_stage==="reporting"){let offset=0;while(true){const data=await props.api("comments?plan_id="+encodeURIComponent(props.plan.id)+"&offset="+offset);for(const r of data.items)attachments.value.push(...r.attachments);offset+=data.items.length;if(!data.items.length||offset>=data.total)break}}}
async function action(x:Row,verb:string,body:Row){await props.api(cardPath(x)+"/"+verb,"POST",{version:x.version,...body});await refresh(); if(selected.value)await loadReports(selected.value);emit("reload")}
function advance(x:Row){
 run(async()=>{
   await action(x,"transition",{stage:"reporting"})
   if(selected.value&&selected.value.id===x.id){
     const current=selected.value
     await loadAttachments(current)
     await nextTick()
     cardPanel.value?.querySelector("textarea")?.focus()
   }
 })
}
function submit(){const x=selected.value;if(x)run(async()=>{await action(x,"report",{text:text.value,attachment_ids:files.value});text.value="";files.value=[]})}
function approve(){const x=selected.value;if(x&&confirm("Утвердить результат мероприятия?"))run(()=>action(x,"accept",{}))}
function reject(){const x=selected.value;if(x&&confirm(x.rework_count?"Повторный отказ заблокирует весь план. Продолжить?":"Все незавершённые плановые даты будут сдвинуты. Продолжить?"))run(async()=>{const out=await props.api(cardPath(x)+"/reject","POST",{version:x.version,shift_days:days.value,reason:reason.value});if(out.blocked){board.value=undefined;selected.value=undefined;reports.value=[];history.value=[];emit("blocked",props.plan.id)}else{await refresh();emit("reload");reason.value=""}})}
function drop(stage:string){const x=board.value?.cards.find((r:Row)=>r.id===dragged.value);dragged.value="";if(x&&writable.value&&x.can_report){if(x.kanban_stage==="implementation"&&stage==="reporting")advance(x);else if(x.kanban_stage==="reporting"&&stage==="acceptance")open(x);}}
function listHistory(){showHistory.value=!showHistory.value;if(showHistory.value)run(async()=>{history.value=(await props.api(base()+"/reworks?limit=100")).items})}
</script>
<template>
<section class="execution" aria-label="Канбан-доска">
  <header class="board-title"><h2>Канбан</h2><button @click="run(refresh)" :disabled="busy">Обновить</button></header>
  <p v-if="error" role="alert">{{error}}</p>
  <template v-if="board&&!board.enabled">
    <p>Контур исполнения не включён.</p><button v-if="manager&&writable" class="primary" @click="enable">Включить Канбан</button>
  </template>
  <template v-else-if="board">
    <div class="board-controls">
      <label v-if="manager&&writable"><input v-model="shared" type="checkbox"/> Для пространства</label>
      <label><input type="checkbox" :checked="shared?!!board.settings.workspace.show_planned:board.settings.effective.show_planned" :disabled="!writable" @change="visibility('show_planned',($event.target as HTMLInputElement).checked)"/> Запланировано</label>
      <label><input type="checkbox" :checked="shared?!!board.settings.workspace.show_done:board.settings.effective.show_done" :disabled="!writable" @change="visibility('show_done',($event.target as HTMLInputElement).checked)"/> Завершено</label>
      <button v-if="writable&&!shared" @click="run(async()=>{await api(base()+'/board/settings','PATCH',{scope:'personal',version:board!.settings.personal.version,show_planned:null,show_done:null});await refresh()})">Настройки пространства</button>
      <button @click="listHistory">История доработок</button>
    </div>
    <div class="kanban-scroll">
      <section v-for="stage in board.stages" :key="stage" :style="color(stages.indexOf(stage))" class="kanban-column" @dragover.prevent @drop.prevent="drop(stage)">
        <h3><i></i>{{ names[stage] }} <span>{{board.cards.filter((x:Row)=>x.kanban_stage===stage).length}}</span></h3>
        <article class="kanban-card" v-for="x in board.cards.filter((r:Row)=>r.kanban_stage===stage)" :key="x.id" :draggable="writable&&x.can_report&&['implementation','reporting'].includes(stage)" @dragstart="dragged=x.id" @dragend="dragged=''">
          <button class="card-name" @click="open(x)" :disabled="busy">{{x.name}}</button>
          <div class="card-tags"><span v-if="x.rework_flag" class="warn">На доработке</span><span v-if="x.overdue" class="late">Просрочено</span></div>
          <small v-if="'assignee_id' in x">{{name(x.assignee_id)}}</small>
          <small>{{x.start||'—'}} – {{x.end||'—'}}</small>
          <small v-if="x.milestones.length">Вехи: {{x.milestones.map((m:Row)=>m.name).join(', ')}}</small>
          <button v-if="writable&&x.can_report&&stage==='implementation'&&selected?.id!==x.id" @click="advance(x)" :disabled="busy">Досрочно к отчёту</button>
          <button v-if="writable&&x.can_report&&stage==='reporting'" @click="open(x)" :disabled="busy">Сдать отчёт</button>
          <button v-if="writable&&x.can_accept&&stage==='acceptance'" @click="open(x)" :disabled="busy">Принять / отклонить</button>
        </article>
      </section>
    </div>
    <section v-if="selected" ref="cardPanel" class="card-detail box">
      <button @click="closeCard">Закрыть карточку</button>
      <h3>{{selected.name}}</h3><span>{{names[selected.kanban_stage]}}</span>
      <button v-if="writable&&selected.can_report&&selected.kanban_stage==='implementation'" class="primary" :disabled="busy" @click="advance(selected)">Досрочно к отчёту</button>
      <h4>Отчёты</h4>
      <p v-if="!reports.length">Отчётов пока нет.</p>
      <article v-for="r in reports" :key="r.id" class="report"><b>Попытка {{r.attempt}}</b><p style="white-space:pre-wrap">{{r.text}}</p><a v-for="f in r.attachments" :key="f.id" :href="'/api/v1/attachments/'+f.id" download>{{f.filename}} </a></article>
      <form v-if="writable&&selected.can_report&&selected.kanban_stage==='reporting'" @submit.prevent="submit">
        <label>Текст отчёта <textarea required v-model.trim="text" rows="5"/></label>
        <label v-if="attachments.length">Вложения из обсуждений<select multiple v-model="files"><option v-for="f in attachments" :value="f.id" :key="f.id">{{f.filename}}</option></select></label>
        <button class="primary" :disabled="busy||!text">Сдать на приёмку</button>
      </form>
      <div v-if="writable&&selected.can_accept&&selected.kanban_stage==='acceptance'">
        <button class="primary" @click="approve" :disabled="busy">Утвердить результат</button>
        <form @submit.prevent="reject">
          <label>Причина отказа <textarea required minlength="5" maxlength="2000" v-model.trim="reason"/></label>
          <label>Сдвиг (дни) <input required type="number" min="1" max="365" v-model.number="days"/></label>
          <p v-if="selected.rework_count">Повторный отказ блокирует весь план.</p>
          <button :disabled="busy">Отклонить</button>
        </form>
      </div>
    </section>
    <section v-if="showHistory"><h3>История доработок</h3><p v-if="!history.length">Доработок нет.</p><div v-for="r in history" :key="r.id" class="report"><b>{{board.cards.find((x:Row)=>x.id===r.item_id)?.name||'Карточка'}} · Отказ {{r.attempt}}</b><p>{{r.reason}} · {{r.shift_days}} дн. {{r.led_to_block?' · Блокировка':''}}</p></div></section>
  </template>
</section>
</template>
<style scoped>
.board-title,.board-controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.board-title{justify-content:space-between}
.kanban-scroll{display:flex;overflow-x:auto;gap:12px;padding:8px 0 16px}
.kanban-column{flex:1 0 220px;min-width:220px;background:#f1f4f8;border:1px solid #dfe5ec;border-radius:12px;padding:10px;min-height:180px}
.kanban-column h3{display:flex;justify-content:space-between;font-size:15px;margin:6px 0 14px}
.kanban-column h3 span{color:#64748b;font-weight:400}
.kanban-card{display:flex;flex-direction:column;align-items:flex-start;gap:8px;background:white;border:1px solid #dfe5ec;border-radius:9px;padding:12px;margin:8px 0;box-shadow:0 2px 6px #2233550b}
.card-name{font-weight:650;text-align:left;border:0;padding:0;background:transparent;color:inherit}
.card-tags{display:flex;gap:5px;flex-wrap:wrap}
.card-detail,.report{padding:14px;border:1px solid #dfe5ec;border-radius:10px;margin:10px 0}
.card-detail textarea{display:block;width:100%}
.kanban-column{background:#edf0f7;border:none;border-radius:16px}
.kanban-column h3{justify-content:flex-start;align-items:center;gap:8px}
.kanban-column h3 span{margin-left:auto}
.kanban-column i{background:var(--accent);height:10px;width:10px;border-radius:3px}
.kanban-card{border:0;border-top:3px solid var(--accent);border-radius:12px;padding:14px}
.kanban-card .card-name{padding:0;background:white;font-size:16px}
.card-detail>.primary{display:flex;margin:14px 0}
.card-detail form label{width:100%}
@media(max-width:680px){.card-detail{scroll-margin:16px}.kanban-column{flex-basis:78%}.execution:has(.card-detail) .kanban-scroll{max-height:235px}.card-detail textarea{min-height:150px}}
</style>
