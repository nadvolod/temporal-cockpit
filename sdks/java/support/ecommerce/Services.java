package io.temporal.tempo.ecommerce;

import io.temporal.tempo.Settings;
import java.util.List;

/** Stand-ins for inventory, payments, shipping and email. Not shown on screen. */
final class Services {
    static final Warehouse warehouse = new Warehouse();
    static final Inventory inventory = new Inventory();
    static final Payments payments = new Payments();
    static final Shipping shipping = new Shipping();
    static final Email email = new Email();

    private Services() {
    }

    static final class Inventory {
        void reserve(List<String> items) {
            Settings.work();
        }

        void release(List<String> items) {
            Settings.work();
        }
    }

    static final class Payments {
        String charge(String orderId, int amount) {
            Settings.work();
            return "ch_" + orderId;
        }

        void refund(String orderId) {
            Settings.work();
        }
    }

    static final class Shipping {
        String createLabel(Order order) {
            Settings.work();
            return "lbl_" + order.id();
        }

        String schedulePickup(String label) {
            Settings.work();
            return "pickup_" + label;
        }
    }

    static final class Email {
        void send(String to, String subject) {
            Settings.work();
        }
    }

    static final class Warehouse {
        void packItem(Order order, int n) {
            Settings.work();
        }

        void unpack(Order order, int count) {
        }
    }
}
