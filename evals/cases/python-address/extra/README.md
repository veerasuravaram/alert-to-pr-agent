# Shop

A small API for customers and shipping prices, in plain Python with no packages.

- `shop/app.py`: finds the handler for a request, and logs server errors
- `shop/customers.py`: add, read and change customers
- `shop/shipping.py`: shipping zones and prices

`PATCH /api/customers/{id}` changes only the fields that are sent. This also counts inside the address: the parts that aren't sent stay as they are.

Run the tests with `python -m unittest discover -s tests -t .`
