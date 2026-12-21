<script setup lang="ts">
import {ref} from "vue";
type Row=Record<string,any>;
const props=defineProps<{api:(p:string,m?:string,b?:unknown)=>Promise<any>}>();
const emit=defineEmits(["open"]);
const show=ref(false),rows=ref<Row[]>([]),error=ref(""),total=ref(0),offset=ref(0);
async function refresh(){try{const d=await props.api("acceptance/queue?limit=50&offset="+offset.value);rows.value=d.items;total.value=d.total;error.value=""}catch(e:any){error.value=e.message; rows.value=[]}}
</script>
<template><section><button @click="show=!show;if(show)refresh()">Очередь приёмки</button><div v-if="show"><h2>Приёмка · {{total}}</h2><p v-if="error" role="alert">{{error}}</p><button @click="refresh">Обновить</button><p v-if="!rows.length">Нет карточек, ожидающих приёмку.</p><div class="line" v-for="r in rows" :key="r.id"><div><b>{{r.name}}</b><p>{{r.workspace_name}} / {{r.plan_name}} · {{r.end||'—'}}</p></div><button @click="emit('open',r.workspace_id,r.plan_id,r.id)">Открыть на доске</button></div><button v-if="offset>0" @click="offset-=50;refresh()">Назад</button><button v-if="offset+rows.length<total" @click="offset+=50;refresh()">Далее</button></div></section></template>
