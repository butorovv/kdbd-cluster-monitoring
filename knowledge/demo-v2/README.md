# Фрагмент результатов V2

Это неизменённые строки из сохранённого офлайн-прогона Summit D2 с δ = 30 с. Источник на машине проекта — `_worknotes/runtime-migration-audit/implementation/rbi2-checks/final-d2-delta30/` рядом с репозиторием V2. Формат описывают [офлайн-экспорт](https://github.com/butorovv/cluster-anomaly-detection-v2/blob/df59b0e1f9e89dc89bdcb9738cd266e8e74fffaa/internal/app/offline/offline.go) и [журнал событий](https://github.com/butorovv/cluster-anomaly-detection-v2/blob/df59b0e1f9e89dc89bdcb9738cd266e8e74fffaa/internal/modules/detection/group/rbi2_event.go).

Выбраны группы `a11` и `a14` с одинаковым положительным интервалом 18 января 2022 года, 08:10:30–08:11:10 UTC. В `events.ndjson` два события. В `evidence.ndjson` восемь положительных тактов. В `raw.ndjson` и `temporal.ndjson` по десять записей, включая такты закрытия. Идентификаторы событий, временные метки и результаты присутствуют в исходных строках V2. Это статистические события из телеметрии, диагноз состояния оборудования в файлах отсутствует.

Идентификатор прогона — `7856d710b43c2cac024b31b145cd6f812d3069bbb2683b9b7372d97570fac9db`.
