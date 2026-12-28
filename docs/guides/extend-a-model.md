# Extend a model from another app

An app can add checks to another app's model without changing it:

```python
from evlet import Extend, ValidationError, validate

class AcmeQuotation(Extend):
    @validate
    def po_needed(self):
        if self.total > 10000 and not self.customer_po:
            raise ValidationError({'customer_po': 'Orders over 10,000 need a PO number'})

    class Meta:
        model = "quotation"                 # or "sales.Quotation"
```

- Register it with `AppDefinition(extensions=(AcmeQuotation,))`. A flat app's `Extend` classes are
  found like its models.
- Its class body holds `@validate` methods and `Meta.model`, nothing else. It cannot add, remove or
  change fields, formulas, states, actions or the model's own checks.
- The model's own checks run first, then those of each extension in app install order.
- A model that does not exist, or a Table row, fails at start-up, naming the extension.
