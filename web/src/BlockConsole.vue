<script setup lang="ts">
import {onMounted, ref} from "vue";
import DiltsWizard from "./DiltsWizard.vue";
type Row=Record<string,any>;
const props=defineProps<{pid:string,api:(p:string,m?:string,b?:unknown)=>Promise<any>,admin:boolean,manager:boolean,readonly:boolean}>();
const emit=defineEmits(["restored"]);
const block=ref<Row>(),progress=ref<Row>(),mine=ref<Row>(),pool=ref<Row>(),error=ref(""),reason=ref(""),days=ref(1),busy=ref(false),repeat=ref(""),excludeId=ref(""),excludeReason=ref(""),generation=ref(0);
const wizard=ref<InstanceType<typeof DiltsWizard>>()
defineExpose({leave:()=>wizard.value?.leave()??true,dirty:()=>!!wizard.value?.dirty})
const names:Row={environment:"Окружение",behavior:"Поведение",capabilities:"Способности",beliefs_values:"Убеждения и ценности",identity:"Идентичность",mission:"Миссия"};
const base=()=> "plans/"+props.pid;
async function load(reset=false){
  error.value="";pool.value=undefined;
  try{
    if(props.admin){block.value=await props.api(base()+"/block")}
    if(!props.admin||block.value?.feature_dilts){
      try{const x=await props.api(base()+"/dilts/my");if(reset||!mine.value||mine.value.session_id!==x.session_id){mine.value=x;generation.value++}}catch(e:any){mine.value=undefined;if(![403,422].includes(e.status))throw e}
      if(props.admin||props.manager){try{progress.value=await props.api(base()+"/dilts")}catch(e:any){if(![403,422].includes(e.status))throw e}}
    }
  }catch(e:any){error.value=e.message}
}
onMounted(()=>load(true));
const stamp=()=>({version:progress.value!.version,session_id:progress.value!.session_id});
async function action(path:string,body:Row,reset=false){if(busy.value)return;busy.value=true;error.value="";try{await props.api(base()+path,"POST",body);await load(reset)}catch(e:any){error.value=e.message;if(e.status===409){await load();error.value="Сессия изменилась. Проверьте обновлённые данные."}}finally{busy.value=false}}
async function readPool(){try{pool.value=await props.api(base()+"/dilts/answers")}catch(e:any){error.value=e.message}}
async function unblock(){if(busy.value||!block.value||!confirm("Разблокировать план и сдвинуть даты незавершённых элементов?"))return;busy.value=true;try{
 const body:Row={version:block.value.version,shift_days:days.value,reason:reason.value,force:block.value.force_available};
 if(!body.force){body.session_id=progress.value?.session_id;body.session_version=progress.value?.version}
 await props.api(base()+"/unblock","POST",body);emit("restored")
}catch(e:any){error.value=e.message;if(e.status===409)await load()}finally{busy.value=false}}
</script>
<template>
<section class="block-console"><h2>План заблокирован</h2><p>Планирование, исполнение, обсуждения и экспорт недоступны.</p><p v-if="error" role="alert">{{error}}</p>
<button @click="load()" :disabled="busy">Обновить состояние</button>
<template v-if="block"><p>Причина: {{block.reason}}</p><p>Сессия Дилтса №{{block.attempt}} · срок до {{new Date(block.deadline_at*1000).toLocaleString('ru-RU')}}</p></template>
<DiltsWizard ref="wizard" v-if="mine" :key="generation" :pid="pid" :api="api" :initial="mine" :readonly="readonly" @submitted="load()" @reload="load(true)"/>
<section v-if="progress"><h3>Прогресс участников · попытка {{progress.attempt}}</h3><p>{{progress.solved?"Сессия решена":"Ожидаются ответы"}} · срок до {{new Date(progress.deadline_at*1000).toLocaleString('ru-RU')}}</p>
<ul><li v-for="r in progress.participants" :key="r.account_id">{{r.display_name}} — {{r.excluded?'Исключён':r.submitted?'Сдал':'Не сдал'}} <span v-if="admin&&r.exclude_reason">({{r.exclude_reason}})</span></li></ul>
<template v-if="admin&&!readonly">
<button v-if="!progress.solved" @click="action('/block/extend',stamp())" :disabled="busy">Продлить на сутки</button>
<form v-if="!progress.solved&&progress.participants.some((x:Row)=>!x.excluded)" @submit.prevent="action('/block/participants/'+encodeURIComponent(excludeId)+'/exclude',{...stamp(),reason:excludeReason})"><label>Исключить участника <select v-model="excludeId" required><option disabled value="">Выберите</option><option v-for="r in progress.participants.filter((x:Row)=>!x.excluded)" :key="r.account_id" :value="r.account_id">{{r.display_name}}</option></select></label><label>Причина исключения <input v-model.trim="excludeReason" required/></label><button :disabled="busy">Исключить</button></form>
<template v-if="progress.solved">
<button @click="readPool">Обезличенные ответы</button><div v-if="pool"><p v-if="pool.warning" class="warn">{{pool.warning}}</p><p v-if="!pool.entries.length">Нет сданных ответов.</p><article class="anonymous" v-for="(entry,i) in pool.entries" :key="i"><b>{{names[entry.level]}}</b><p>{{entry.text}}</p></article></div>
<form @submit.prevent="action('/dilts/rerun',{...stamp(),comment:repeat},true)"><label>Комментарий к общему повтору <textarea v-model.trim="repeat" required/></label><button :disabled="busy">Назначить общий повтор</button></form>
</template>
</template></section>
<form v-if="admin&&block&&!readonly&&(block.force_available||progress?.solved)" @submit.prevent="unblock"><p v-if="block.force_available">В MVP-3 доступна принудительная разблокировка (A17).</p><label>Причина <textarea required minlength="5" v-model.trim="reason"/></label><label>Сдвиг на (дни) <input required type="number" min="1" max="365" v-model.number="days"/></label><button class="primary" :disabled="busy">{{block.force_available?'Принудительно разблокировать':'Разблокировать план'}}</button></form>
<p v-if="!mine&&!progress&&!admin">Обратитесь к администратору организации.</p>
</section>
</template>
<style scoped>.block-console{border:1px solid #e6bca7;background:#fff8f4;border-radius:12px;padding:20px;margin-top:16px}.anonymous{background:white;border:1px solid #dfe5ec;border-radius:8px;padding:12px;margin:8px 0}.anonymous p{white-space:pre-wrap;overflow-wrap:anywhere}</style>
