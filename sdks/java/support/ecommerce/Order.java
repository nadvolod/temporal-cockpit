package io.temporal.cockpit.ecommerce;

import java.util.List;

public record Order(String id, List<String> items, int total, String customer, String address) {
    public Order withTotal(int newTotal) {
        return new Order(id, items, newTotal, customer, address);
    }

    public String summary() {
        return String.join(", ", items);
    }
}
