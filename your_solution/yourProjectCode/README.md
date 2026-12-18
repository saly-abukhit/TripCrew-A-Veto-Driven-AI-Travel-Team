# איך מריצים

```bash
# מתיקיית השורש של הריפו. Python 3.8 ומעלה, בלי התקנות ובלי מפתחות.
python3 your_solution/yourProjectCode/run.py                 # מריץ את הצוות על s1..s4 וכותב ל-your_solution/outputs/
python3 instructions_and_data/selfValidationTool/validate.py # הבודק העצמי
python3 your_solution/yourProjectCode/agent_tests.py         # בדיקה בודדת לכל סוכן (stage3-agents/*/test_*.json)
python3 -m unittest discover -s your_solution/yourProjectCode/tests -v   # 10 בדיקות אוטומטיות
python3 your_solution/yourProjectCode/run.py --llm            # אופציונלי: מודל שפה מציע מסלולים (דורש ANTHROPIC_API_KEY)
```

## מבנה הקוד
| קובץ | מה בו |
|---|---|
| `trip_team/orchestrator.py` | `TravelAgent`: סדר עבודה, ניתוב פסילות, עד 3 סבבים, בחירת יעד, `infeasible` וחלופות, `trace` |
| `trip_team/agents.py` | `LogisticsAgent`, `ItineraryAgent`, `BudgetAgent`, `GuardAgent` (הודעה נכנסת, הודעה יוצאת, בלי הפניה בין סוכנים) |
| `trip_team/tools.py` | כלים דטרמיניסטיים: טעינת חבילת הנתונים (המקור היחיד לעובדות), חישוב עלות מדויק, חלון זמן, חדרים |
| `trip_team/llm.py`, `trip_team/report.py` | לקוח מודל שפה אופציונלי (עם דחיית הצעות פגומות) / דוח קריא בעברית |
| `run.py` / `agent_tests.py` / `tests/` | הרצה על התרחישים (גם ל-`reports/`) / בדיקה בודדת לכל סוכן / בדיקות אוטומטיות |

`.env.example`: ברירת המחדל לא קוראת לשום שירות ברשת ואינה צריכה מפתחות. המפתח נדרש רק ב-`--llm`.
