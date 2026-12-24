# Tableau des reviews et des fusions Wave 10

État relevé à la date du manifeste. Les checks ignorés doivent rester
justifiés par le périmètre du workflow. Une base empilée doit être
fusionnée puis reciblée avant une nouvelle validation.

| PR | HEAD | Base | Actions et autres checks | Codacy | Snyk | Reviews ouvertes | Décision |
|---|---|---|---|---|---|---:|---|
| [#1560](https://github.com/jejellyroll-fr/fpdb-3/pull/1560) | `924b4165e949fcca8bc4a74d8b80222f164b23eb` | `development` | 2 QUEUED | IN_PROGRESS | SUCCESS | 0 | bloquée par checks ou reviews |
| [#1561](https://github.com/jejellyroll-fr/fpdb-3/pull/1561) | `7b154b8072eb79fe00300924552958c9742ec6b4` | `development` | réussis ou ignorés | SUCCESS | SUCCESS | 0 | fusionnée `11d61a1d343d4d67189c0e8a8e3e8be4a3e035a3` |
| [#1567](https://github.com/jejellyroll-fr/fpdb-3/pull/1567) | `49193f26b33900e442013b24e6bbf35e8f6caf12` | `development` | réussis ou ignorés | SUCCESS | SUCCESS | 0 | fusionnée `b6020fe8bbfa41374e5d94a6386b8fe8d27776b0` |
| [#1568](https://github.com/jejellyroll-fr/fpdb-3/pull/1568) | `f689f5f43079aa21c61f873345f00c96dde52dd3` | `development` | réussis ou ignorés | SUCCESS | SUCCESS | 0 | fusionnée `562441914280c0db88ce4713af32ebc53e8c74b5` |
| [#1569](https://github.com/jejellyroll-fr/fpdb-3/pull/1569) | `713b0808a6ed156748ea282308fd8cf4719e3d1c` | `development` | 1 IN_PROGRESS, 8 QUEUED | SUCCESS | SUCCESS | 0 | preuve native autorisée manquante |
| [#1570](https://github.com/jejellyroll-fr/fpdb-3/pull/1570) | `b944293e457293d486a8a589f65d1809895bb0b1` | `development` | 10 QUEUED | IN_PROGRESS | SUCCESS | 0 | bloquée par checks ou reviews |
| [#1571](https://github.com/jejellyroll-fr/fpdb-3/pull/1571) | `f1ebbbb49ef5811cf94bd65d1763b6ab48db8c7a` | `codex/wave9-draw-evidence` | réussis ou ignorés | SUCCESS | SUCCESS | 0 | bloquée par checks ou reviews et dépendances |
| [#1572](https://github.com/jejellyroll-fr/fpdb-3/pull/1572) | `eb787eb4f0a9b0f137397793b076dc0b25baf49b` | `codex/wave10-fixed-limit-pr` | réussis ou ignorés | SUCCESS | SUCCESS | 0 | bloquée par checks ou reviews et dépendances |
| [#1573](https://github.com/jejellyroll-fr/fpdb-3/pull/1573) | `ebe0635eddedd295ac9a4b919d2c25c96cba8e2b` | `codex/wave9-draw-evidence` | réussis ou ignorés | SUCCESS | SUCCESS | 0 | bloquée par checks ou reviews et dépendances |
| [#1575](https://github.com/jejellyroll-fr/fpdb-3/pull/1575) | `57a0c45420de924e225e763c0f75eff3a51bfa4a` | `codex/wave9-draw-evidence` | réussis ou ignorés | ACTION_REQUIRED | SUCCESS | 3 | bloquée par checks ou reviews et dépendances |

Les détails des checks, la décision GitHub et la capacité de fusion
figurent dans le [manifeste](wave10-execution-manifest.json).
Aucune fusion ne doit utiliser un résultat obtenu sur un ancien SHA.
