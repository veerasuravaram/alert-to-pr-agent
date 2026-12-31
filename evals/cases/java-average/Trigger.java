import java.util.List;
import shop.*;

public class Trigger {
    public static void main(String[] arguments) {
        new App(List.of(new Order(10, true), new Order(20, true))).handle("GET", "/api/orders/average");
    }
}
