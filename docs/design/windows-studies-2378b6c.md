# Очередь сравнения на Windows · 2378b6c

[Проверка установленного приложения](https://github.com/hnsik/seo-hub-studio/actions/runs/50890798859/job/157088366641) · [Сценарий проверки](https://github.com/hnsik/seo-hub-studio/blob/b4a30f26b7eb2de7439b57cb2ddc3ad18339114f/.github/validation/installed-live-study.py)

21 декабря 2026 на Windows Server 2022 x64 в очередь добавлены 17 адресов §16. Приложение сохранило 15 отчётов с PNG шириной 390 px. Для остальных адресов сохранились неудачные попытки. Отсутствующий HTTP-статус означает, что код ответа не получен. Пустая ячейка не приравнивается к нулю.

| Адрес | HTTP | HTML, мс | Слова | Внутренние ссылки | Внешние ссылки | Изображения | Без alt | PNG |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| [aviamastersfaq.co.uk](https://aviamastersfaq.co.uk/) | 504 | — | — | — | — | — | — | — |
| [avia-masters2.uk](https://avia-masters2.uk/) | 200 | 203 | 2790 | 33 | 4 | 23 | 0 | Да |
| [towerrushonlinegame.org](https://towerrushonlinegame.org/) | 200 | 609 | 1150 | 46 | 0 | 18 | 0 | Да |
| [tower-rush-play.ca](https://tower-rush-play.ca/) | 200 | 735 | 4858 | 96 | 1 | 27 | 0 | Да |
| [fallingpickaxe.cc](https://fallingpickaxe.cc/) | 200 | 828 | 1071 | 44 | 0 | 9 | 0 | Да |
| [lightningstormgame.ru](https://lightningstormgame.ru/) | 200 | 1031 | 171 | 7 | 3 | 3 | 0 | Да |
| [mainkr.vercel.app](https://mainkr.vercel.app/) | 200 | 203 | 190 | 2 | 3 | 2 | 0 | Да |
| [falling-pickaxe.vip](https://falling-pickaxe.vip/en) | 200 | 328 | 921 | 26 | 6 | 11 | 0 | Да |
| [towerush.mobi](https://towerush.mobi/) | 200 | 953 | 3580 | 51 | 10 | 14 | 0 | Да |
| [viper-royale.live](https://viper-royale.live/ru/) | 200 | 750 | 659 | 23 | 0 | 2 | 0 | Да |
| [viperroyale.io](https://viperroyale.io/) | 200 | 656 | 1255 | 73 | 7 | 10 | 0 | Да |
| [wheel-out.ru](https://wheel-out.ru/) | 200 | 2047 | 853 | 7 | 1 | 5 | 0 | Да |
| [wheelout.best](https://wheelout.best/) | 200 | 891 | 1285 | 43 | 2 | 14 | 0 | Да |
| [wheelout.org](https://wheelout.org/) | — | — | — | — | — | — | — | — |
| [tappybird.ing](https://tappybird.ing/) | 200 | 844 | 4368 | 44 | 1 | 15 | 0 | Да |
| [tappybirds.com](https://tappybirds.com/) | 200 | 828 | 150 | 4 | 0 | 5 | 0 | Да |
| [tappy-bird-game.ru](https://tappy-bird-game.ru/) | 200 | 2703 | 966 | 15 | 0 | 2 | 0 | Да |

**Первый прогон.** [При первом запуске](https://github.com/hnsik/seo-hub-studio/actions/runs/50890798859/job/157086251486) сохранены 15 отчётов и 14 изображений. Для avia-masters2.uk не был получен PNG. В таблице показан повторный прогон того же установщика и того же сценария в новой среде. Он сохранил 15 отчётов и 15 изображений. Причина пропуска при первом запуске не установлена.

**Методика.** Обработан каждый адрес один раз. После восьми запросов очередь заново считана из базы. Проверены отчёты, сводка и журнал ошибок. При повторном чтении PNG проверены контрольные суммы SHA-256. Повторная команда после завершения не изменила очередь. Исходная страница проекта осталась без изменений.

Слова и ссылки подсчитаны по распознанным статическим блокам и HTML. Ссылки считаются по вхождениям HTTP(S) с разделением по имени хоста. Время включает запрос HTML и декодирование. На замеры влияют сеть и состояние внешнего сайта. Снимки созданы без скриптов и внешних ресурсов. Отдельные [измерения импорта](windows-comparison-2378b6c.md) сопоставляют восстановленный дизайн с исходной страницей.
