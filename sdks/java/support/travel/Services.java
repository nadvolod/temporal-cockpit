package io.temporal.tempo.travel;

import io.temporal.tempo.Settings;

/** Stand-ins for the airline's booking system, hotels, the card network and email. Not shown on screen. */
final class Services {
    static final Seats seats = new Seats();
    static final Flights flights = new Flights();
    static final Hotels hotels = new Hotels();
    static final Cards cards = new Cards();
    static final Email email = new Email();

    private Services() {
    }

    static final class Flights {
        void hold(String route) {
            Settings.work();
        }

        void release(String route) {
            Settings.work();
        }

        String ticket(String bookingId, String passport) {
            Settings.work();
            return "tkt_" + bookingId;
        }

        String confirmSeat(Booking booking) {
            Settings.work();
            return "seat_" + booking.id();
        }
    }

    static final class Hotels {
        String book(Booking booking) {
            Settings.work();
            return "htl_" + booking.id();
        }
    }

    static final class Cards {
        String charge(String bookingId, int amount) {
            Settings.work();
            return "ch_" + bookingId;
        }

        void refund(String bookingId) {
            Settings.work();
        }
    }

    static final class Email {
        void send(String to, String subject) {
            Settings.work();
        }
    }

    static final class Seats {
        void assign(Booking booking, int n) {
            Settings.work();
        }

        void release(Booking booking, int count) {
        }
    }
}
