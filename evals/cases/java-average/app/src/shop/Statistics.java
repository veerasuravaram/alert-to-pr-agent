package shop;

import java.util.List;

final class Statistics {
    /** The average amount, rounded down. */
    static int average(List<Order> orders) {
        if (orders.isEmpty()) {
            return 0;
        }
        List<Order> counted = orders.stream().filter(order -> !order.cancelled()).toList();
        int sum = counted.stream().mapToInt(Order::amount).sum();
        return sum / counted.size();
    }
}
