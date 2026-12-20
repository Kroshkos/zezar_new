<script setup lang="ts">
import { onMounted, onUnmounted, ref } from "vue";
type Row = Record<string, any>;
const { api } = defineProps<{
  api: (p: string, m?: string, b?: unknown) => Promise<any>;
}>();
const names: Row = {
  assigned: "Назначение",
  dependent_deadline_shifted: "Сдвиг срока",
  edit_conflict: "Конфликт правок",
  mentioned: "Упоминание",
  status_changed: "Статус и прогресс",
  invite_or_role_changed: "Приглашения и роли",
  workspace_archived: "Пространство в архиве",
  card_stage_changed: "Стадия карточки",
  card_overdue: "Просрочка",
  report_submitted: "Отчёт сдан",
  acceptance_pending: "Ожидается приёмка",
  accepted: "Результат принят",
  rejected_rework: "Доработка",
  plan_blocked: "Блокировка",
  plan_unblocked: "Разблокировка",
  dilts_assigned: "Назначен опрос",
  dilts_submitted: "Опрос пройден",
  dilts_deadline_missed: "Пропущен срок",
  dilts_rerun: "Повтор опроса",
};
const count = ref(0),
  rows = ref<Row[]>([]),
  prefs = ref<Row>(),
  error = ref(""),
  link = ref(""),
  opened = ref(false),
  offset = ref(0),
  total = ref(0),
  saved = ref("");
let timer: number;
async function run(fn: () => Promise<void>) {
  error.value = "";
  saved.value = "";
  try {
    await fn();
  } catch (e: any) {
    error.value = e.message;
  }
}
async function refresh() {
  count.value = (await api("notifications/unread-count")).count;
}
async function list() {
  const r = await api("notifications?limit=10&offset=" + offset.value);
  rows.value = r.items;
  total.value = r.total;
  await refresh();
}
function toggle() {
  opened.value = !opened.value;
  if (opened.value)
    run(async () => {
      prefs.value = await api("me/notifications");
      await list();
    });
}
function read(ids: string[]) {
  run(async () => {
    await api("notifications/read", "POST", { ids });
    await list();
  });
}
onMounted(() => {
  run(refresh);
  timer = window.setInterval(() => {
    if (!document.hidden) refresh().catch(() => {});
  }, 15000);
});
onUnmounted(() => clearInterval(timer));
</script>
<template>
  <div class="bell">
    <button @click="toggle" :aria-expanded="opened">
      🔔 Уведомления · <span aria-live="polite">{{ count }}</span>
    </button>
    <section v-if="opened">
      <h2>Уведомления</h2>
      <p role="alert" v-if="error">{{ error }}</p>
      <button @click="run(list)">Обновить</button>
      <button
        v-if="rows.some((x) => !x.read_at)"
        @click="read(rows.map((x) => x.id))"
      >
        Прочитать на странице
      </button>
      <p v-if="!rows.length">Уведомлений пока нет</p>
      <div class="line" v-for="n in rows" :key="n.id">
        <span
          >{{ n.reminder_hours ? "Напоминание о Дилтсе ("+n.reminder_hours+" ч)" : names[n.event_type] }} ·
          {{ new Date(n.created / 1e6).toLocaleString("ru") }}</span
        >
        <a
          v-if="n.plan_id"
          :href="'/?workspace=' + n.workspace_id + '&plan=' + n.plan_id"
          >Открыть план</a
        >
        <button v-if="!n.read_at" @click="read([n.id])">Прочитано</button>
      </div>
      <button
        v-if="offset"
        @click="
          offset -= 10;
          run(list);
        "
      >
        Назад
      </button>
      <button
        v-if="offset + 10 < total"
        @click="
          offset += 10;
          run(list);
        "
      >
        Далее
      </button>
      <details v-if="prefs">
        <summary>Каналы и Telegram</summary>
        <button
          v-if="!prefs.telegram_linked"
          @click="
            run(async () => {
              link = (await api('me/telegram/link-token', 'POST')).url;
            })
          "
        >
          Подключить Telegram
        </button>
        <button
          v-else
          @click="
            run(async () => {
              await api('me/telegram', 'DELETE');
              link = '';
              prefs = await api('me/notifications');
            })
          "
        >
          Отключить Telegram
        </button>
        <a
          v-if="link && !prefs.telegram_linked"
          :href="link"
          target="_blank"
          rel="noopener noreferrer"
          >Запустить бота</a
        >
        <p>
          Привязка бота действует для аккаунта. Настройки каналов относятся к
          выбранной организации.
        </p>
        <div class="channels">
          <b>Событие</b><b>В приложении</b><b>Telegram</b>
          <template v-for="(cfg, key) in prefs.channels" :key="key"
            ><span>{{ names[key] }}</span>
            <input
              type="checkbox"
              v-model="cfg.in_app"
              :aria-label="names[key] + ' в приложении'" />
            <input
              type="checkbox"
              v-model="cfg.telegram"
              :aria-label="names[key] + ' в Telegram'"
          /></template>
        </div>
        <button
          class="primary"
          @click="
            run(async () => {
              prefs = await api('me/notifications', 'PATCH', {
                version: prefs!.version,
                channels: prefs!.channels,
              });
              saved = 'Настройки сохранены';
            })
          "
        >
          Сохранить настройки
        </button>
        <p role="status">{{ saved }}</p>
      </details>
    </section>
  </div>
</template>
<style scoped>
.bell {
  margin-bottom: 16px;
}
.line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.6rem;
  padding: 0.6rem 0;
  border-bottom: 1px solid #d2dcd6;
}
.line span {
  margin-right: auto;
}
.line a {
  margin: 0;
}
.channels {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 28% 25%;
  font-size: 14px;
  gap: 10px 4px;
  margin: 18px 0;
}
.channels input {
  height: 20px;
  accent-color: #125e4c;
}
</style>
