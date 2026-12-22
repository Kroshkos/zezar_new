<script setup lang="ts">
import {ref} from "vue";
type Row={id:string;login:string;display_name:string;version:number;must_change:boolean};
const props=defineProps<{api:(path:string,method?:string,body?:unknown)=>Promise<any>;orgs:{id:string;name:string;status?:string}[];clean?:boolean}>();
const rows=ref<Row[]>([]), query=ref(""), offset=ref(0), total=ref(0);
const error=ref(""), notice=ref(""), busy=ref(false), loaded=ref(false);
const form=ref({tenant_id:"",org_role:"org_member",login:"",display_name:"",password:""});
const resetId=ref(""), password=ref("");
async function run(fn:()=>Promise<void>){if(busy.value)return;busy.value=true;error.value="";notice.value="";try{await fn()}catch(e){error.value=(e as Error).message}finally{busy.value=false}}
async function load(){const res=await props.api("operator/local-accounts?q="+encodeURIComponent(query.value)+"&offset="+offset.value);rows.value=res.items;total.value=res.total;loaded.value=true}
function create(){run(async()=>{try{const result=await props.api("operator/local-accounts","POST",form.value);notice.value="Создан аккаунт: "+result.login+". Передайте временный пароль сотруднику безопасным способом.";form.value.login="";form.value.display_name="";query.value="";offset.value=0;await load()}finally{form.value.password=""}})}
function reset(row:Row){run(async()=>{try{await props.api("operator/local-accounts/"+row.id+"/reset-password","POST",{version:row.version,password:password.value});notice.value="Пароль сброшен. Все сеансы завершены.";resetId.value="";await load()}finally{password.value=""}})}
</script>
<template>
<details @toggle="($event.target as HTMLDetailsElement).open&&!loaded&&run(load)">
<summary>Учётные записи · Вход по паролю</summary>
<p>Создайте локальный аккаунт для сотрудника без Яндекс ID. При первом входе сотрудник обязан сменить пароль.</p>
<form class="local-form" @submit.prevent="create">
<label>Организация <select v-model="form.tenant_id" required><option disabled value="">Выберите организацию</option><option v-for="o in orgs.filter(x=>x.status!=='archived')" :key="o.id" :value="o.id">{{o.name}}</option></select></label>
<label v-if="!clean">Роль <select v-model="form.org_role"><option value="org_member">Участник</option><option value="org_manager">Менеджер организации</option><option value="org_admin">Администратор организации</option></select></label>
<label>Имя сотрудника <input v-model="form.display_name" required maxlength="200" autocomplete="off"/></label>
<label>Логин <input v-model="form.login" required maxlength="128" autocomplete="off"/></label>
<label>Временный пароль <input v-model="form.password" type="password" required minlength="12" maxlength="128" autocomplete="new-password"/></label>
<button :disabled="busy">Создать аккаунт</button>
</form>
<p v-if="error" role="alert">{{error}}</p><p v-if="notice" role="status">{{notice}}</p>
<h3>Локальные аккаунты</h3>
<form @submit.prevent="run(async()=>{offset=0;await load()})"><input aria-label="Поиск по логину" v-model="query" placeholder="Поиск по логину"/><button :disabled="busy">Найти</button></form>
<p v-if="loaded&&!rows.length">Аккаунты не найдены.</p>
<article v-for="row in rows" :key="row.id" class="local-row">
<div><strong>{{row.display_name}}</strong> · {{row.login}} <small>{{row.must_change?'Ожидает смены пароля':'Пароль установлен'}}</small></div>
<button @click="resetId=row.id;password=''" :disabled="busy">Сбросить пароль</button>
<form v-if="resetId===row.id" @submit.prevent="reset(row)">
<label>Новый временный пароль <input v-model="password" type="password" minlength="12" maxlength="128" autocomplete="new-password" required/></label>
<p>Все сеансы сотрудника будут завершены.</p>
<button :disabled="busy">Подтвердить сброс</button><button type="button" @click="resetId='';password=''">Отмена</button>
</form>
</article>
<div v-if="total>50" class="row"><button :disabled="busy||offset===0" @click="run(async()=>{offset-=50;await load()})">Назад</button><span>{{offset+1}}–{{Math.min(offset+50,total)}} из {{total}}</span><button :disabled="busy||offset+50>=total" @click="run(async()=>{offset+=50;await load()})">Далее</button></div>
</details>
</template>
<style scoped>
.local-form{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;align-items:end}
.local-form label,.local-row label{display:grid;gap:6px;min-width:0}
.local-row{padding:12px 0;border-bottom:1px solid #e1e5ef}
.local-row small{display:block;color:#68758e}
</style>
