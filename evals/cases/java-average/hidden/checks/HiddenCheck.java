package checks;

import java.util.List;
import shop.*;

public class HiddenCheck {
    public static void main(String[] arguments) {
        check(List.of(new Order(10, true), new Order(20, true)), "200 0");
        check(List.of(new Order(10, false), new Order(20, false), new Order(600, true)), "200 15");
        check(List.of(), "200 0");
    }

    private static void check(List<Order> orders, String expected) {
        String answer = new App(orders).handle("GET", "/api/orders/average");
        assert answer.equals(expected) : answer;
    }
}
