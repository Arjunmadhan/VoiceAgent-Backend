import os
from decimal import Decimal


def cost(*components):
    estimate = Decimal(0)
    for quantity, variable, divisor in components:
        if quantity is None:
            return None
        if quantity == 0:
            continue
        rate = os.getenv(variable)
        if not rate:
            return None
        estimate += Decimal(quantity) * Decimal(rate) / Decimal(divisor)
    return estimate


def usage(query, turn, service, model, provider_id=None, input_tokens=None, cached=None, output=None,
          units=None, estimate=None, provider="sarvam"):
    rate_version = "GEMINI_PRICE_VERSION" if provider == "gemini" else "PRICE_VERSION"
    query("""insert into usage(turn,provider,service,model,provider_id,input_tokens,cached_tokens,output_tokens,
             units,estimate_inr,rate_version) values(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
             on conflict(provider,service,model,provider_id) do nothing""",
          (turn, provider, service, model, provider_id, input_tokens, cached, output, units, estimate,
           os.getenv(rate_version)))
