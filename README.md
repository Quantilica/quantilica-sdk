# quantilica-sdk

SDKs oficiais da [API v2 da Quantilica](https://quantilica.com): séries temporais,
lote, busca, divulgações e painéis. Um repositório, dois pacotes, com versões
independentes.

| Linguagem | Pacote | Instalação | Documentação |
|---|---|---|---|
| Python (>= 3.12) | `quantilica-sdk` (módulo `quantilica.api`) | `uv add quantilica-sdk` | [`python/README.md`](python/README.md) |
| R (>= 4.1) | `quantilica` | `pak::pak("Quantilica/quantilica-sdk/r")` | [`r/README.md`](r/README.md) |

```python
from quantilica.api import Quantilica

q = Quantilica(api_key="qd_live_...")
print(q.series("bcb:433").metadata()["label"])
```

```r
library(quantilica)
client <- quantilica_client()  # lê QUANTILICA_API_KEY
quantilica_series(client, "bcb:433")$label
```

## Releases

- Python: tag `python-vX.Y.Z` publica no PyPI.
- R: tag `r-vX.Y.Z` cria a release no GitHub.

As mudanças de cada versão estão no [`CHANGELOG.md`](CHANGELOG.md). Para relatar uma
vulnerabilidade, veja [`SECURITY.md`](SECURITY.md).

## Licença

MIT.
