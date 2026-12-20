<script setup lang="ts">
import { ref } from "vue";
type Row = Record<string, any>;
const props = defineProps<{
  api: (s: string, m?: string, b?: unknown) => Promise<any>;
  operator: boolean;
}>();
const rows = ref<Row[]>([]),
  panel = ref<Row>(),
  backups = ref<Row[]>([]),
  error = ref(""),
  message = ref(""),
  enabled = ref(false),
  result = ref<Row>(),
  offset = ref(0);
async function run(fn: () => Promise<void>) {
  error.value = "";
  try {
    await fn();
  } catch (e: any) {
    error.value = e.message;
  }
}
async function load() {
  rows.value = (
    await props.api(
      (props.operator ? "operator/audit" : "orgs/current/audit") +
        "?limit=25&offset=" +
        offset.value,
    )
  ).items;
  if (props.operator) {
    panel.value = await props.api("operator/panel");
    backups.value = (await props.api("operator/backups")).items;
    message.value = panel.value!.maintenance.message;
    enabled.value = panel.value!.maintenance.enabled;
  }
}
</script>
<template>
  <details @toggle="($event.target as HTMLDetailsElement).open && run(load)">
    <summary>{{ operator ? "Панель оператора" : "Аудит организации" }}</summary>
    <p role="alert" v-if="error">{{ error }}</p>
    <template v-if="panel">
      <div class="stats">
        <article>
          <small>p95 чтения</small>
          <h2>{{ panel.read_p95 ?? "—" }} мс</h2>
        </article>
        <article>
          <small>p95 записи</small>
          <h2>{{ panel.write_p95 ?? "—" }} мс</h2>
        </article>
        <article>
          <small>Ошибки 5xx</small>
          <h2>{{ panel.errors }}</h2>
        </article>
        <article>
          <small>Очередь Telegram</small>
          <h2>{{ panel.queue }}</h2>
        </article>
        <article>
          <small>База данных</small>
          <h2>{{ (panel.db_bytes / 1e6).toFixed(2) }} МБ</h2>
        </article>
        <article>
          <small>Свободно на томе</small>
          <h2>{{ (panel.volume_free / 1e9).toFixed(2) }} ГБ</h2>
        </article>
      </div>
      <form
        @submit.prevent="
          run(async () => {
            await api('operator/maintenance', 'POST', {
              version: panel!.maintenance.version,
              enabled,
              message,
            });
            await load();
          })
        "
      >
        <label
          ><input type="checkbox" v-model="enabled" /> Баннер
          обслуживания</label
        ><input v-model="message" aria-label="Текст баннера" /><button>
          Сохранить
        </button>
      </form>
      <h2>Резервные копии</h2>
      <p v-if="panel.restore">
        Последняя проверка · {{ panel.restore.ok ? "Успешно" : "Ошибка" }}
      </p>
      <button
        @click="
          run(async () => {
            await api('operator/backups', 'POST');
            await load();
          })
        "
      >
        Создать бэкап
      </button>
      <article v-for="b in backups" :key="b.id">
        {{ b.id }} · {{ (b.bytes / 1e6).toFixed(2) }} МБ
        <a :href="'/api/v1/operator/backups/' + b.id + '/download'" download
          >Скачать</a
        >
        <button
          @click="
            run(async () => {
              result = await api(
                'operator/backups/' + b.id + '/restore-test',
                'POST',
              );
            })
          "
        >
          Проверить восстановление
        </button>
      </article>
      <p v-if="result">Проверено · {{ result.seconds.toFixed(2) }} с</p>
    </template>
    <h2>Аудит</h2>
    <article v-for="r in rows" :key="r.id">
      <small>{{ new Date(r.at / 1e6).toLocaleString("ru") }}</small>
      <p>{{ r.action }} · {{ r.target || "—" }}</p>
      <small
        >Организация {{ r.tenant_id || "платформа" }} · {{ r.actor_id }}</small
      >
    </article>
    <button
      v-if="offset"
      @click="
        offset -= 25;
        run(load);
      "
    >
      Назад</button
    ><button
      v-if="rows.length === 25"
      @click="
        offset += 25;
        run(load);
      "
    >
      Далее</button
    ><button @click="run(load)">Обновить</button>
  </details>
</template>
<style scoped>
.stats {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(125px, 1fr));
  gap: 8px;
}
.stats article {
  padding: 12px;
  margin: 0;
}
a {
  margin: 0;
}
article {
  overflow-wrap: anywhere;
}
</style>
