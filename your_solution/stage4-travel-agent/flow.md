# תרשים זרימה

```mermaid
flowchart TD
    S["תרחיש sN"] --> TA["travel_agent: פותח משימה"]
    TA --> LOOP{{"לכל יעד ב-destinations_allowed"}}

    LOOP --> G1["guard.screen<br/>דרכון, abroad_only, מסמכים"]
    G1 -->|"וטו"| X1["יעד נפסל<br/>(נרשם ב-trace)"]
    G1 -->|"approve"| B1["budget.estimate<br/>עלות קבועה מינימלית מול תקציב ותקרות"]
    B1 -->|"וטו: גם הזול ביותר חורג"| X1
    B1 -->|"approve"| R["סבב r = 1"]

    R --> L["logistics.propose/revise<br/>טיסות, מלון, חדרים"]
    L --> I["itinerary.propose/revise<br/>מסלול יומי על חלון הזמן"]
    I --> DRAFT["טיוטה"]
    DRAFT --> B2["budget.review"]
    DRAFT --> G2["guard.review"]
    B2 --> J{"שניהם approve?"}
    G2 --> J

    J -->|"כן"| OK["יעד כשיר + ציון"]
    J -->|"לא, r < 3"| ROUTE["travel_agent מתרגם פסילות להנחיות<br/>מדרגות: חסימה | תזונה: חסימה | חריגה: תקרות"]
    ROUTE -->|"r = r + 1"| L
    J -->|"לא, r = 3"| ESC1["escalate: היעד נפסל"]

    OK --> NEXT{"יש עוד יעדים?"}
    X1 --> NEXT
    ESC1 --> NEXT
    NEXT -->|"כן"| LOOP
    NEXT -->|"לא"| ANY{"יש יעד כשיר?"}

    ANY -->|"כן"| PICK["בחירת היעד עם הציון הגבוה"]
    PICK --> F["trip_plan: feasible<br/>+ documents + budget + tradeoffs"]

    ANY -->|"לא"| STOP["עצירה: לא ממציאים פתרון"]
    STOP --> ALT["לכל אילוץ ב-budget, abroad_only,<br/>everyone_travels, passport:<br/>אותו תהליך מלא עם האילוץ משוחרר"]
    ALT --> INF["trip_plan: infeasible<br/>violated_constraints + לפחות 2 חלופות מלאות<br/>+ question_for_human אחת"]

    F --> T["trace_sN.json"]
    INF --> T
```

## מי הודעה לְמי (תמיד דרך travel_agent)

```mermaid
sequenceDiagram
    participant TA as travel_agent
    participant LG as logistics
    participant IT as itinerary
    participant BG as budget
    participant GD as guard
    TA->>GD: screen(יעד)
    GD-->>TA: approve / veto
    TA->>BG: estimate(יעד)
    BG-->>TA: approve + מרווח
    TA->>LG: propose
    LG-->>TA: טיסות + לינה + חלון זמן
    TA->>IT: propose(חלון)
    IT-->>TA: מסלול
    par בדיקה מקבילה
        TA->>BG: review(טיוטה)
        BG-->>TA: veto + תקרות
    and
        TA->>GD: review(טיוטה)
        GD-->>TA: veto + פריטים חסומים
    end
    TA->>IT: revise(חסימות + תקרות)
    IT-->>TA: מסלול מתוקן
    TA->>BG: review
    TA->>GD: review
    BG-->>TA: approve
    GD-->>TA: approve
```
