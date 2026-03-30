# metar_bot — Bot de METAR/TAF para Telegram
Região de Curitiba | MX Linux | Netbook

---

## 1. Dependências

```bash
pip install requests
```

Só isso. A API da aviationweather.gov não precisa de chave.

---

## 2. Configurar o bot no Telegram

### 2.1 Criar o bot
1. Abra o Telegram e fale com **@BotFather**
2. Mande `/newbot` e siga as instruções
3. Anote o **token** (formato `123456789:AAF...`)

### 2.2 Descobrir seu chat_id
1. Fale qualquer coisa pro bot recém-criado
2. Acesse no navegador:
   ```
   https://api.telegram.org/botSEU_TOKEN/getUpdates
   ```
3. Procure `"chat":{"id":XXXXXXX}` — esse número é seu chat_id

---

## 3. Configurar o script

Edite as linhas no topo de `metar_bot.py`:

```python
"telegram_token":   "123456789:AAF...",
"telegram_chat_id": "987654321",
```

---

## 4. Testar manualmente

```bash
# Envia o TAF do dia
python3 metar_bot.py --taf

# Checa METARs e envia alertas (se houver)
python3 metar_bot.py --checar
```

---

## 5. Configurar o crontab

```bash
crontab -e
```

Cole no final:

```cron
# TAF diário às 07:00
0 7 * * * python3 /caminho/para/metar_bot.py --taf

# Checagem de hora em hora: 07h–17h
0 7-17 * * * python3 /caminho/para/metar_bot.py --checar

# Última checagem do dia: 17:30
30 17 * * * python3 /caminho/para/metar_bot.py --checar
```

Substitua `/caminho/para/` pelo caminho real, ex: `/home/seu_usuario/`.

---

## 6. O que o bot monitora

### --taf (07:00)
- TAF decodificado do SBCT (Afonso Pena)
- Cada grupo (BASE / TEMPO / BECMG / PROB) com vento, visibilidade, nuvens e fenômenos em texto legível
- Alerta destacado se houver TS/TSRA/VCTS na previsão

### --checar (07:00–17:30)
**Aeroporto principal — SBCT:**
- Queda de pressão ≥ 2 hPa entre leituras consecutivas
- Queda ≥ 4 hPa em 3h (frente rápida)
- Teto (BKN/OVC) abaixando e abaixo de 3000ft
- Chuva ou trovoada presente (RA, SHRA, TSRA, TS)
- VCTS (trovoada na vizinhança)
- Rajada acima de 20kt
- Mudança de direção do vento ≥ 60° (passagem de frente)
- Visibilidade < 1500m

**Sentinelas (triângulação de direção):**
| ICAO | Direção | Significado |
|------|---------|-------------|
| SBBI | Local   | Já chegou em CWB |
| SSYA | SW      | Frentes frias (entrada clássica) |
| SBLO | N       | Sistema vindo do norte |
| SBNF | W       | Sistemas do litoral/oeste |
| SBFL | SE      | Sistemas do litoral sul |

Se CB/TCU ou TS/VCTS aparecer em qualquer sentinela, o bot avisa com a direção de origem.

### Anti-spam
Cada alerta tem uma janela de 90 minutos — o mesmo alerta não é enviado mais de uma vez nesse período.

---

## 7. Ajustar limiares

Edite o `CONFIG` no topo do script:

```python
"vento_rajada_kt":         20,   # kt — mude pra 15 se quiser mais sensível
"teto_alerta_ft":          3000, # ft
"pressao_queda_2leituras": 2.0,  # hPa
"pressao_queda_3h":        4.0,  # hPa
"visib_alerta_m":          1500, # m
```
