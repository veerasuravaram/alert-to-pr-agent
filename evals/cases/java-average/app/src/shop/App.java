package shop;

import java.util.List;

public class App {
    private final List<Order> orders;

    public App(List<Order> orders) {
        this.orders = orders;
    }

    /** Returns the status and the answer. */
    public String handle(String method, String path) {
        if (!method.equals("GET") || !path.equals("/api/orders/average")) {
            return "404 Not found";
        }
        try {
            return "200 " + Statistics.average(orders);
        } catch (RuntimeException error) {
            System.err.println("500 on GET /api/orders/average");
            error.printStackTrace();
            return "500 Something went wrong";
        }
    }
}
