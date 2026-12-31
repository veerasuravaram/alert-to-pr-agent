package checks;

import java.util.List;
import shop.*;

public class AverageCheck {
    public static void main(String[] arguments) {
        check(List.of(new Order(10, false), new Order(25, false)), "200 17");
        check(List.of(), "200 0");
    }

    private static void check(List<Order> orders, String expected) {
        String answer = new App(orders).handle("GET", "/api/orders/average");
        assert answer.equals(expected) : answer;
    }
}
