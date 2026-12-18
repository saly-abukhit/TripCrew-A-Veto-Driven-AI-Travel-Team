# דיאגרמת הצוות

הסוכנים **לא מדברים זה עם זה**. כל הודעה (הצעה, פסילה, תיקון) עוברת דרך סוכן הנסיעות ונרשמת ב-`trace`.

```mermaid
flowchart TD
    S[("תרחיש s1..s4<br/>scenarios/*.json")] --> TA

    TA{{"travel_agent<br/>סוכן הנסיעות (Orchestrator)"}}

    subgraph proposers ["מציעים"]
        LG["logistics<br/>טיסות, מלון, חדרים"]
        IT["itinerary<br/>מסלול יומי"]
    end

    subgraph reviewers ["בודקים עם זכות וטו"]
        BG["budget<br/>תקציב מדויק"]
        GD["guard<br/>חוקים, דרכון, מדרגות, תזונה"]
    end

    TA <-->|"propose / revise"| LG
    TA <-->|"propose / revise"| IT
    TA <-->|"approve / VETO"| BG
    TA <-->|"approve / VETO"| GD

    D[("חבילת הנתונים<br/>transport, hotels,<br/>activities, rules")] -.->|"קריאה בלבד, לפי id"| LG
    D -.-> IT
    D -.-> BG
    D -.-> GD

    TA -->|"הכול מאושר"| OK["trip_plan: feasible"]
    TA -->|"אין פתרון / 3 סבבים"| H["trip_plan: infeasible<br/>+ שאלה לנועה + חלופות"]
    TA --> TR[("trace_sN.json")]
```

## חלוקת האחריות במבט אחד

```mermaid
flowchart LR
    subgraph money ["כסף"]
        BG2["budget: וטו על תקציב קבוצתי ואישי"]
    end
    subgraph rules ["חוקים ואנשים"]
        GD2["guard: וטו על דרכון, מסמכים, מדרגות, תזונה, שעות, כרטיסים, מיטות"]
    end
    subgraph make ["יצירה"]
        LG2["logistics"]
        IT2["itinerary"]
    end
    make -->|"טיוטה"| money
    make -->|"טיוטה"| rules
    money -->|"וטו + תקרות"| make
    rules -->|"וטו + פריטים חסומים"| make
```
