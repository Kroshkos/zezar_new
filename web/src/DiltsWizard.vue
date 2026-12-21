<script setup lang="ts">
import {computed,onBeforeUnmount,ref} from "vue";
type Row=Record<string,any>;
const props=defineProps<{pid:string,api:(p:string,m?:string,b?:unknown)=>Promise<any>,initial:Row,readonly:boolean}>();
const emit=defineEmits(["submitted","reload"]);
const levels=[["environment","Окружение","Где, когда, с кем и в каких условиях выполняется работа?"],["behavior","Поведение","Что конкретно я делаю в проекте?"],["capabilities","Способности","Как я это делаю, каких навыков не хватает?"],["beliefs_values","Убеждения и ценности","Почему это важно, что мешает или помогает верить в результат?"],["identity","Идентичность","Кто я в этом проекте, какова моя роль и ответственность?"],["mission","Миссия","Ради чего большего я работаю, каков вклад в цель проекта?"]];
const data=ref<Row>({...props.initial}),answers=ref<Record<string,string>>({...props.initial.answers}), persisted=ref<Record<string,string>>({...props.initial.answers});
const step=ref(0),confirmReady=ref(false),error=ref(""),saved=ref(""),busy=ref(false),conflict=ref(false);
const level=computed(()=>levels[step.value][0]), chars=computed(()=>Array.from((answers.value[level.value]||"").trim()).length);
const valid=computed(()=>levels.every(x=>Array.from((answers.value[x[0]]||"").trim()).length>=100));
let timer:number|undefined, inflight:Promise<boolean>|undefined;
const base=()=> "plans/"+props.pid+"/dilts/my";
const dirty=computed(()=>!data.value.submitted&&levels.some(([key])=>(answers.value[key]||"")!==(persisted.value[key]||"")))
async function leave(){
 if(busy.value)return false
 if(!dirty.value&&!inflight)return true
 busy.value=true
 try{return await flush()&&!dirty.value}finally{busy.value=false}
}
defineExpose({leave,dirty})
function reloadAttempt(){if(!dirty.value||confirm('Загрузить серверный вариант и отказаться от несохранённого текста?'))emit('reload')}
function changed(){saved.value="Есть несохранённый текст"; if(timer)window.clearTimeout(timer); timer=window.setTimeout(()=>void flush(),700);}
async function flush():Promise<boolean>{
  if(timer)window.clearTimeout(timer);
  if(inflight){const ok=await inflight;return ok&&(!dirty.value||await flush())}
  if(conflict.value||data.value.submitted||props.readonly)return !conflict.value;
  const job=async()=>{try{error.value="";for(const [key] of levels){
    while((answers.value[key]||"")!==(persisted.value[key]||"")){
      const text=answers.value[key]||"";
      const r=await props.api(base()+"/levels/"+key,"PUT",{session_id:data.value.session_id,version:data.value.version,text});
      data.value.version=r.version;persisted.value[key]=text;
    }
  }saved.value="Черновик сохранён";return true}catch(e:any){error.value=e.message;if([409,403,404].includes(e.status))conflict.value=true;return false}};
  inflight=job();try{return await inflight}finally{inflight=undefined}
}
async function go(i:number){if(busy.value)return;busy.value=true;try{if(await flush())step.value=i}finally{busy.value=false}}
async function submit(){if(!valid.value||!confirmReady.value||busy.value)return;busy.value=true;try{
  if(!await flush())return;
  await props.api(base()+"/submit","POST",{session_id:data.value.session_id,version:data.value.version,answers:levels.map(([level])=>({level,text:answers.value[level]})),checklist_confirmed:true});
  data.value.submitted=true;emit("submitted")
}catch(e:any){error.value=e.message;if([409,403,404].includes(e.status))conflict.value=true}finally{busy.value=false}}
onBeforeUnmount(()=>{if(timer)window.clearTimeout(timer)});
</script>
<template>
<section class="dilts-wizard">
<h2>Пирамида Дилтса</h2>
<p>Попытка {{data.attempt}} · срок до {{new Date(data.deadline_at*1000).toLocaleString('ru-RU')}}</p>
<p v-if="data.rerun_comment">Комментарий к повтору: {{data.rerun_comment}}</p>
<p v-if="data.overdue&&!data.submitted" class="warn">Срок истёк. Ответы по-прежнему можно отправить.</p>
<p v-if="data.submitted">Ответы отправлены. План остаётся заблокированным до решения администратора.</p>
<p v-if="error" role="alert">{{error}} <button v-if="conflict" @click="reloadAttempt">Загрузить текущую попытку</button></p>
<div class="steps" aria-label="Уровни Дилтса"><button v-for="(x,i) in levels" :key="x[0]" :aria-current="step===i?'step':undefined" :disabled="busy" @click="go(i)">{{i+1}}. {{x[1]}}</button></div>
<h3>{{levels[step][1]}}</h3><p>{{levels[step][2]}}</p>
<p>Не указывайте ФИО, контакты, идентификаторы и подробности, раскрывающие автора. Семантическая анонимность свободного текста не гарантируется.</p>
<label>Ответ <textarea v-model="answers[level]" rows="7" :disabled="readonly||data.submitted||conflict||busy" @input="changed"/></label>
<div class="wizard-foot"><span aria-live="polite">{{chars}} / минимум 100 символов</span><span role="status">{{saved}}</span></div>
<div class="wizard-foot"><button :disabled="step===0||busy" @click="go(step-1)">Назад</button><button v-if="step<5" :disabled="busy" @click="go(step+1)">Далее</button><button v-if="!readonly&&!data.submitted" :disabled="busy||conflict" @click="flush">Сохранить черновик</button></div>
<form v-if="!data.submitted&&!readonly&&step===5" @submit.prevent="submit"><label><input type="checkbox" v-model="confirmReady" required/> Подтверждаю, что все шесть уровней заполнены и я готов отправить ответы.</label><button class="primary" :disabled="!valid||!confirmReady||busy||conflict">Отправить ответы</button></form>
</section>
</template>
<style scoped>
.dilts-wizard{border:1px solid #dfe5ec;background:white;padding:16px;border-radius:12px;margin:12px 0}
.steps{display:flex;flex-wrap:wrap;gap:6px;margin:14px 0}.steps [aria-current]{background:#e8efff;border-color:#6e91db}
.dilts-wizard textarea{width:100%;display:block;box-sizing:border-box;resize:vertical}.wizard-foot{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;margin:8px 0}.wizard-foot span{font-size:.875rem}
</style>
