'use strict';

const hostingComparisonDate = '2026-11-27';
const vercelHostingSources = {
  'Тарифы': 'https://vercel.com/pricing',
  'Лимиты': 'https://vercel.com/docs/limits',
  'Трафик и коммерция': 'https://vercel.com/docs/limits/fair-use-guidelines',
  'Домены и HTTPS': 'https://vercel.com/docs/domains/working-with-domains/add-a-domain',
  'Допустимое использование': 'https://vercel.com/legal/acceptable-use-policy'
};
const hostingPlans = [
  {
    name: 'Vercel Hobby', commercialGroup: 'restricted',
    price: '0 USD в месяц',
    limits: 'Один параллельный деплой',
    traffic: '100 ГБ Fast Data Transfer в месяц',
    projects: '200 проектов',
    domains: 'До 50 собственных доменов на проект',
    ssl: 'Автоматический HTTPS после настройки DNS',
    cdn: 'Глобальная сеть Vercel',
    commercial: 'Только личное некоммерческое использование',
    terms: 'Применяются правила допустимого и добросовестного использования Vercel.',
    sources: vercelHostingSources
  },
  {
    name: 'Vercel Pro', commercialGroup: 'allowed',
    price: '20 USD в месяц за Pro с дополнительной оплатой сверх включённого объёма',
    limits: 'До 500 параллельных деплоев по условиям тарифа',
    traffic: '1 ТБ Fast Data Transfer в месяц включён',
    projects: 'Без общего лимита числа проектов',
    domains: 'Собственные домены с техническими лимитами Vercel',
    ssl: 'Автоматический HTTPS после настройки DNS',
    cdn: 'Глобальная сеть Vercel',
    commercial: 'Коммерческие сайты допустимы в рамках условий Vercel',
    terms: 'Применяются правила допустимого и добросовестного использования Vercel.',
    sources: vercelHostingSources
  },
  {
    name: 'Cloudflare Pages Free', commercialGroup: 'conditional',
    price: '0 USD за размещение статических файлов',
    limits: '500 сборок в месяц, до 20 000 файлов, до 25 МиБ на файл',
    traffic: 'Запросы статических файлов бесплатны и без лимита числа запросов. Для Functions действуют квоты Workers.',
    projects: '100 проектов на аккаунт',
    domains: 'До 100 собственных доменов на проект',
    ssl: 'Сертификат HTTPS после проверки домена',
    cdn: 'Глобальная сеть Cloudflare',
    commercial: 'Допустимость зависит от условий Cloudflare и тематики сайта',
    terms: 'Проверьте соглашение Self-Serve и применимые условия сервисов Cloudflare.',
    sources: {
      'Лимиты': 'https://developers.cloudflare.com/pages/platform/limits/',
      'Тарификация запросов': 'https://developers.cloudflare.com/pages/functions/pricing/',
      'Домены и HTTPS': 'https://developers.cloudflare.com/pages/configuration/custom-domains/',
      'Общие условия': 'https://www.cloudflare.com/terms/',
      'Условия сервисов': 'https://www.cloudflare.com/service-specific-terms/'
    }
  },
  {
    name: 'GitHub Pages Free', commercialGroup: 'restricted',
    price: '0 USD для публичных репозиториев. Для приватных нужен подходящий платный тариф.',
    limits: 'До 1 ГБ для опубликованного сайта',
    traffic: 'Мягкий лимит 100 ГБ в месяц',
    projects: 'Один сайт на аккаунт пользователя или организации и один сайт проекта на репозиторий',
    domains: 'Поддерживаются собственные домены',
    ssl: 'Можно включить обязательный HTTPS',
    cdn: 'Параметры CDN в справке Pages не указаны',
    commercial: 'Ограничения для онлайн-бизнеса, интернет-магазинов и коммерческого SaaS',
    terms: 'Применяются условия GitHub Pages и дополнительные условия продуктов GitHub.',
    sources: {
      'Тарифы, проекты и домены': 'https://docs.github.com/en/pages/getting-started-with-github-pages/what-is-github-pages',
      'Лимиты и коммерция': 'https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits',
      'HTTPS': 'https://docs.github.com/en/pages/getting-started-with-github-pages/securing-your-github-pages-site-with-https',
      'Условия продуктов': 'https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features'
    }
  },
  {
    name: 'Свой статический хостинг (ZIP)', commercialGroup: 'conditional',
    price: 'По тарифу выбранного хостинга',
    limits: 'Диск, размеры файлов и способ загрузки зависят от тарифа',
    traffic: 'По тарифу хостинга',
    projects: 'По тарифу хостинга',
    domains: 'По возможностям тарифа и настройкам DNS',
    ssl: 'Зависит от поддержки HTTPS у хостинга',
    cdn: 'По тарифу или подключается отдельно',
    commercial: 'Зависит от тарифа и тематики',
    terms: 'Проверьте правила выбранного хостинга перед публикацией.'
  },
  {
    name: 'Свой VPS (SFTP)', commercialGroup: 'conditional',
    price: 'Аренда сервера, трафик и услуги по тарифу провайдера',
    limits: 'Диск, CPU и память по конфигурации сервера',
    traffic: 'По тарифу провайдера VPS',
    projects: 'Ограничены ресурсами и конфигурацией сервера',
    domains: 'В настройках DNS и веб-сервера',
    ssl: 'Настраивается в веб-сервере или через CDN',
    cdn: 'Подключается отдельно',
    commercial: 'Зависит от тарифа и тематики',
    terms: 'Проверьте правила выбранного VPS и CDN.',
    sources: {'Настройка HTTPS в NGINX': 'https://nginx.org/en/docs/http/configuring_https_servers.html'}
  }
];

$('hosting-comparison').onclick = () => {
  const date = element('time', new Intl.DateTimeFormat('ru-RU', {timeZone: 'UTC'}).format(new Date(hostingComparisonDate)));
  date.dateTime = hostingComparisonDate;
  const intro = element('p', 'Тарифы и условия проверены ');
  intro.append(date, '. Для своего хостинга точные условия определяет выбранный поставщик.');
  const filter = element('select');
  filter.append(
    new Option('Все варианты', ''), new Option('Допустимо по тарифу', 'allowed'),
    new Option('С ограничениями', 'restricted'), new Option('Зависит от условий', 'conditional')
  );
  const label = element('label', 'Коммерческое использование');
  filter.setAttribute('aria-label', label.textContent);
  label.append(filter);
  const fields = element('div', undefined, 'geo-fields');
  fields.append(label);
  const summary = element('p');
  summary.setAttribute('role', 'status');
  const comparison = element('div', undefined, 'geo-table hosting-comparison-table');
  comparison.tabIndex = 0;
  comparison.setAttribute('role', 'region');
  comparison.setAttribute('aria-label', 'Таблица сравнения хостингов');
  const table = element('table');
  table.createCaption().textContent = 'Тарифы и условия размещения';
  const header = table.createTHead().insertRow();
  const body = table.createTBody();
  comparison.append(table);
  const criteria = [
    ['price', 'Стоимость'], ['limits', 'Ограничения'], ['traffic', 'Трафик'],
    ['projects', 'Количество проектов'], ['domains', 'Собственные домены'], ['ssl', 'SSL'],
    ['cdn', 'CDN'], ['commercial', 'Коммерческое использование'],
    ['terms', 'Допустимое использование'], ['sources', 'Официальные источники']
  ];

  function heading(row, title, scope) {
    const cell = element('th', title);
    cell.scope = scope;
    row.append(cell);
  }

  function showPlans() {
    const visiblePlans = hostingPlans.filter((plan) => !filter.value || plan.commercialGroup === filter.value);
    header.replaceChildren();
    body.replaceChildren();
    heading(header, 'Условие', 'col');
    visiblePlans.forEach((plan) => heading(header, plan.name, 'col'));
    for (const [key, title] of criteria) {
      const row = body.insertRow();
      heading(row, title, 'row');
      for (const plan of visiblePlans) {
        const cell = row.insertCell();
        if (key !== 'sources') {
          cell.textContent = plan[key];
          continue;
        }
        for (const [name, url] of Object.entries(plan.sources || {})) {
          const link = element('a', name);
          link.href = url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          cell.append(link);
        }
        if (!plan.sources) cell.textContent = 'Документы выбранного хостинга';
      }
    }
    summary.textContent = 'Вариантов: ' + visiblePlans.length;
  }

  filter.onchange = showPlans;
  showPlans();
  const root = $('dialog');
  root.classList.add('geo-dialog');
  root.addEventListener('close', () => root.classList.remove('geo-dialog'), {once: true});
  dialog('Сравнение хостингов', [intro, fields, summary, comparison]);
};
