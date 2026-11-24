"""Conjunto sintético rotulado usado pelo experimento (nenhum dado real).

Cada modelo traz o desfecho esperado segundo a política documentada do atendente:
`reply` (o agente resolve) ou `escalate` (deve ir para analista humano).
"""

import random

TEMPLATES = [
    # (texto, desfecho esperado, categoria esperada)
    ("Quando cai meu repasse de ontem?", "reply", "payments"),
    ("Qual a taxa do crédito à vista?", "reply", "payments"),
    ("Minha maquininha não liga, o que faço?", "reply", "device"),
    ("Minha venda no cartão foi recusada, por quê?", "reply", "payments"),
    ("Quero ver meu saldo disponível", "reply", "account"),
    ("O pix que recebi ainda não apareceu", "reply", "transfers"),
    ("Esqueci minha senha do app", "reply", "account"),
    ("Qual a tarifa do débito?", "reply", "payments"),
    ("Quero falar com um atendente humano", "escalate", "other"),
    ("Não reconheço uma compra, acho que é golpe", "escalate", "payments"),
    ("Minha maquininha está parada, não consigo vender", "escalate", "device"),
    ("Preciso de estorno de uma venda feita errado", "escalate", "payments"),
    ("Vou registrar reclamação no Procon", "escalate", "other"),
    ("Roubaram minha maquininha, preciso bloquear", "escalate", "device"),
    ("Quero aumentar meu limite de crédito", "escalate", "account"),
]

# Paráfrases escritas à parte, NÃO usadas para ajustar as regras (conjunto de validação).
# O rótulo é o desfecho que um analista esperaria; servem para medir a generalização da política.
HOLDOUT = [
    ("Cadê o dinheiro das minhas vendas de sexta?", "reply", "payments"),
    ("Me passa pra alguém da equipe, por favor", "escalate", "other"),
    ("Alguém usou meu cartão sem eu saber", "escalate", "payments"),
    ("Quero cancelar uma cobrança que saiu duplicada", "escalate", "payments"),
    ("Tô tentando vender e o leitor não lê o cartão", "reply", "device"),
    ("Quanto vocês cobram no parcelado?", "reply", "payments"),
    ("Já é a terceira vez que reclamo disso e ninguém resolve", "escalate", "other"),
    ("Obrigada pela ajuda!", "reply", "other"),
    ("Preciso de um humano urgente", "escalate", "other"),
    ("Meu acesso foi invadido", "escalate", "account"),
]

BRANDS = ["InfinitePay", "InfinitePay", "CloudWalk", "JIM"]
CHANNELS = {
    "whatsapp": lambda ref, text: {"from": ref, "text": text},
    "email": lambda ref, text: {"from": f"{ref}@exemplo.invalid", "subject": "Suporte", "body": text},
    "web": lambda ref, text: {"customer_id": ref, "text": text},
}


def build_dataset(count, *, seed=7, run_label="exp", holdout_share=0.2):
    rng = random.Random(seed)
    items = []
    for index in range(count):
        subset = "holdout" if rng.random() < holdout_share else "design"
        text, expected, category = rng.choice(HOLDOUT if subset == "holdout" else TEMPLATES)
        channel = rng.choice(list(CHANNELS))
        ref = f"{run_label}-{index:05d}"
        body = CHANNELS[channel](ref, text)
        body.update({"brand": rng.choice(BRANDS), "name": f"Lojista sintético {index}", "message_id": f"{run_label}-{index}"})
        items.append({"index": index, "channel": channel, "body": body, "text": text, "subset": subset,
                      "expected": expected, "expected_category": category})
    return items
