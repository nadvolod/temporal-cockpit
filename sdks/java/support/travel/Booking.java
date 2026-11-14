package io.temporal.cockpit.travel;

public record Booking(String id, String route, int nights, int total, String traveler, String passport) {
    public Booking withTotal(int newTotal) {
        return new Booking(id, route, nights, newTotal, traveler, passport);
    }

    public String summary() {
        return route + " · " + nights + " night" + (nights != 1 ? "s" : "");
    }
}
