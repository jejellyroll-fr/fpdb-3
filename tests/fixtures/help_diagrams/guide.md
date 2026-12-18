# Synthetic guide

Read [the other page](other.md) and see ![a picture](pixel.png) beside it.

## The flow

```mermaid
flowchart LR
    A["Start — dépôt 📥"] --> B{Valide ?}
    B -- "oui ✅" --> C["Rendu"]
    B -- "non ❌" --> D["Fallback"]
```

Some inline code: `![not an image](nope.png)` stays text.

````python
# an ordinary code fence whose content mentions mermaid
```mermaid
this line is fence content, not a diagram
```
print("done")
````

## The sequence

~~~mermaid
sequenceDiagram
    participant A as Lecteur Qt
    participant B as Build
    A->>B: demande le guide
    B-->>A: image locale ✅
~~~

Trailing paragraph with [a link](other.md#section).
