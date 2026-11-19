package io.temporal.tempo.travel;

import static io.temporal.tempo.travel.Services.cards;
import static io.temporal.tempo.travel.Services.email;
import static io.temporal.tempo.travel.Services.flights;
import static io.temporal.tempo.travel.Services.hotels;

import io.temporal.activity.ActivityInterface;
import io.temporal.activity.ActivityMethod;
import io.temporal.failure.ApplicationFailure;
import io.temporal.tempo.Settings;
import java.util.concurrent.ThreadLocalRandom;

@ActivityInterface
interface BookingActivities {
    @ActivityMethod(name = "hold_flight")
    void holdFlight(Booking booking);

    @ActivityMethod(name = "charge_card")
    String chargeCard(Booking booking);

    @ActivityMethod(name = "book_hotel")
    String bookHotel(Booking booking);

    @ActivityMethod(name = "issue_ticket")
    String issueTicket(Booking booking, String passport);

    @ActivityMethod(name = "send_itinerary")
    void sendItinerary(Booking booking);

    @ActivityMethod(name = "release_flight")
    void releaseFlight(Booking booking);

    @ActivityMethod(name = "refund_card")
    void refundCard(Booking booking);
}

class CardNetworkError extends RuntimeException {
    CardNetworkError(String message) {
        super(message);
    }
}

class InvalidPassport extends RuntimeException {
    InvalidPassport(String message) {
        super(message);
    }
}

class BookingActivitiesImpl implements BookingActivities {
    // @tempo begin fn:hold_flight
    @Override
    public void holdFlight(Booking booking) {
        flights.hold(booking.route());
    }
    // @tempo end

    // @tempo begin fn:charge_card
    @Override
    public String chargeCard(Booking booking) {
        if (ThreadLocalRandom.current().nextDouble() < Settings.paymentFailureRate()) { // @tempo knob:payment_failure_rate
            throw new CardNetworkError("card network timeout"); // @tempo fail:charge_card
        }
        return cards.charge(booking.id(), booking.total());
    }
    // @tempo end

    // @tempo begin fn:book_hotel
    @Override
    public String bookHotel(Booking booking) {
        if (Settings.shipFails()) { // @tempo knob:ship_fails
            throw ApplicationFailure.newNonRetryableFailure("hotel sold out", "HotelSoldOut"); // @tempo fail:book_hotel
        }
        return hotels.book(booking);
    }
    // @tempo end

    // @tempo begin fn:issue_ticket
    @Override
    public String issueTicket(Booking booking, String passport) {
        if (!passport.matches("[A-Z0-9]{9}")) {
            throw new InvalidPassport("passport number '" + passport + "' must be 9 letters or digits"); // @tempo fail:issue_ticket
        }
        return flights.ticket(booking.id(), passport);
    }
    // @tempo end

    // @tempo begin fn:send_itinerary
    @Override
    public void sendItinerary(Booking booking) {
        email.send(booking.traveler(), "Your trip is booked");
    }
    // @tempo end

    // @tempo begin fn:release_flight
    @Override
    public void releaseFlight(Booking booking) {
        flights.release(booking.route());
    }
    // @tempo end

    // @tempo begin fn:refund_card
    @Override
    public void refundCard(Booking booking) {
        cards.refund(booking.id());
    }
    // @tempo end
}
